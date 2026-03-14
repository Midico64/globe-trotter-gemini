import asyncio
import os
import sys
import time
import uuid
import warnings
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv('GOOGLE_API_KEY')
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# Add the current directory to sys.path so we can import from agents and tools
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from google.adk import Runner
from google.adk.agents.live_request_queue import LiveRequestQueue
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.genai import types

warnings.filterwarnings("ignore", category=UserWarning, module="pydantic")
import logging
logging.getLogger("google_adk").setLevel(logging.CRITICAL)

# Explicitly map GOOGLE_API_KEY to GEMINI_API_KEY so the ADK does not hunt for Google Cloud Service Accounts
if "GOOGLE_API_KEY" in os.environ and "GEMINI_API_KEY" not in os.environ:
    os.environ["GEMINI_API_KEY"] = os.environ["GOOGLE_API_KEY"]

# Global Agent/Service References
game_master_instance = None
memory_service = None
guesser_voice_agent = None

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
app = FastAPI()

# Cloud Run Master Alignment: Trust X-Forwarded-Proto headers strictly to prevent WebSocket downgrades
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    # Cloud Run Content Security Policy to allow AudioWorklet and WebSocket connections
    response.headers["Content-Security-Policy"] = "default-src * 'unsafe-inline' 'unsafe-eval' data: blob:; connect-src * wss: ws:;"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response

# Global Game State
game_start_time = 0
current_session_id = None
stop_event = None
timer_task_handle = None

@app.on_event("startup")
async def startup_event():
    global stop_event
    stop_event = asyncio.Event()
    
    # Initialize agents in background so port binds immediately
    asyncio.create_task(initialize_adk_agents())

async def initialize_adk_agents():
    global game_master_instance, memory_service, guesser_voice_agent
    import agents.orchestrator as gm
    import tools.game_logic as ms
    import agents.guesser_voice as gva
    
    game_master_instance = gm.game_master_instance
    memory_service = ms.memory_service
    guesser_voice_agent = gva.guesser_voice_agent
    print("ADK models and agents successfully initialized in background.")

@app.post("/api/start")
async def start_game():
    global game_start_time, stop_event, current_session_id, timer_task_handle
    
    try:
        # 1. Provide an API key if not set
        if not os.getenv("GOOGLE_API_KEY"):
            return {"error": "GOOGLE_API_KEY environment variable is missing."}
            
        if not game_master_instance or not memory_service:
            return {"error": "Agents are still initializing. Please wait a moment."}

        # 2. Resets global state
        if timer_task_handle:
            timer_task_handle.cancel()
            
        stop_event.clear()
        game_start_time = float('inf')
        current_session_id = f"session_{uuid.uuid4()}"

        # 3. GameMaster initializes the round
        secret_word, hint, available_words = game_master_instance.get_initial_state()

        await memory_service.create_session(
            app_name="concept_guesser",
            user_id="local_user",
            session_id=current_session_id,
            state={
                "app:secret_word": secret_word,
                "app:hint": hint,
                "app:user_score": 0,
                "app:time_bonus": 0,
                "app:available_words": available_words
            }
        )

        return {"status": "success", "message": "Game started successfully."}
    except Exception as e:
        import traceback
        error_msg = traceback.format_exc()
        print(f"FATAL START ERROR: {error_msg}")
        return {"error": f"Internal Server Crash: {str(e)} | Details: {error_msg}"}

@app.get("/api/state")
async def get_state():
    if not current_session_id or not memory_service:
        return {"error": "Game session not found or still initializing."}
        
    latest_session = await memory_service.get_session(
        app_name="concept_guesser",
        user_id="local_user",
        session_id=current_session_id
    )
    
    if not latest_session:
        return {"error": "Game session not found. Call /api/start first."}
        
    final_score = latest_session.state.get('app:user_score', 0)
    secret_word = latest_session.state.get('app:secret_word', '')
    hint = latest_session.state.get('app:hint', '')
    time_bonus = latest_session.state.get('app:time_bonus', 0)
    
    elapsed = 0 if game_start_time == float('inf') else time.time() - game_start_time
    remaining_time = max(0, 60 + time_bonus - int(elapsed))
    
    return {
        "active_word": secret_word,
        "hint": hint,
        "user_score": final_score,
        "remaining_time": remaining_time,
        "is_game_over": stop_event.is_set()
    }

@app.post("/api/skip")
async def skip_current_word():
    if not current_session_id or not memory_service:
        return {"error": "Game session not found or still initializing."}
        
    session = await memory_service.get_session(app_name="concept_guesser", user_id="local_user", session_id=current_session_id)
    if not session:
        return {"error": "Session not found."}
        
    state = session.state
    available_words = state.get('app:available_words', [])
    
    if available_words:
        import random
        import time
        from google.adk.events import Event, EventActions
        
        new_item = random.choice(available_words)
        available_words.remove(new_item)
        
        new_time_bonus = state.get('app:time_bonus', 0) - 5
        
        state_changes = {
            'app:secret_word': new_item['word'],
            'app:hint': new_item['hint'],
            'app:available_words': available_words,
            'app:time_bonus': new_time_bonus
        }
        
        actions_with_update = EventActions(state_delta=state_changes)
        system_event = Event(
            invocation_id="api_skip_update",
            author="system",
            actions=actions_with_update,
            timestamp=time.time()
        )
        await memory_service.append_event(session, system_event)
        
        return {"message": "Skipped successfully", "new_word": new_item['word']}
    else:
        return {"error": "Out of words"}

@app.websocket("/ws/audio")
async def audio_endpoint(websocket: WebSocket):
    await websocket.accept()
    print("WebSocket Handshake Successful")
    await websocket.send_json({"type": "connection_established"})
    
    # Capture the current active session specifically for this connection
    session_id = current_session_id
    if not session_id or not guesser_voice_agent or not memory_service:
        await websocket.close()
        return

    session = await memory_service.get_session(app_name="concept_guesser", user_id="local_user", session_id=session_id)
    if not session:
        await websocket.close()
        return
        
    runner = Runner(app_name="concept_guesser", agent=guesser_voice_agent, session_service=memory_service)
    live_request_queue = LiveRequestQueue()
    run_config = RunConfig(
        streaming_mode=StreamingMode.BIDI, 
        response_modalities=[types.Modality.AUDIO],
        output_audio_transcription=types.AudioTranscriptionConfig()
    )

    async def upstream_task():
        """Captures audio from the WebSocket and streams it to the agent."""
        # Force the voice agent to start by sending an initial prompt, but wait a second 
        # so ADK has time to establish the connection and send the mandatory Gemini Setup packet FIRST.
        await asyncio.sleep(1.0)
        state = session.state
        secret_word = state.get("app:secret_word", "Unknown")
        initial_text = f"Welcome to Concept Guesser! Your secret word to guess is '{secret_word}'. I will listen to your description. When you are 100% sure the user has described the secret word, shout out the correct word out loud and celebrate! After you speak your celebration, append exactly: SIGNAL_CORRECT_GUESS. Remember to interject every 3-5 seconds with 'Thinking' sounds or encouragement while I am describing the word!"
        initial_prompt = types.Content(parts=[types.Part(text=initial_text)])
        live_request_queue.send_content(initial_prompt)

        session_mime_type = "audio/pcm;rate=16000"
        
        try:
            while not stop_event.is_set():
                message = await websocket.receive()
                if "text" in message:
                    import json
                    text_data = message["text"]
                    try:
                        parsed = json.loads(text_data)
                        if parsed.get("type") == "start":
                            session_mime_type = parsed.get("mimeType", "audio/pcm;rate=16000")
                            print(f"Received explicit Start payload. Stream locked. Configuration: {session_mime_type}")
                        elif parsed.get("type") == "ping":
                            pass  # Safely ignore the keep-alive
                    except Exception:
                        if text_data == "ping":
                            pass
                    continue
                elif "bytes" in message:
                    data = message["bytes"]
                    blob = types.Blob(mime_type=session_mime_type, data=data)
                    live_request_queue.send_realtime(blob)
        except WebSocketDisconnect:
            pass
        except Exception as e:
            if not stop_event.is_set():
                print(f"REASON FOR DISCONNECT (upstream_task): {e}", file=sys.stderr)

    async def downstream_task():
        """Receives audio from the agent and plays it through the WebSocket."""
        global game_start_time, timer_task_handle
        timer_started = False
        
        async def timer_task_loop():
            try:
                while not stop_event.is_set():
                    session_state = await memory_service.get_session(app_name="concept_guesser", user_id="local_user", session_id=session_id)
                    time_bonus = session_state.state.get("app:time_bonus", 0) if session_state else 0
                    elapsed = time.time() - game_start_time
                    if elapsed >= (60 + time_bonus):
                        stop_event.set()
                        break
                    await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                pass

        try:
            async for event in runner.run_live(session=session, live_request_queue=live_request_queue, run_config=run_config):
                if stop_event.is_set():
                    break
                    
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.inline_data and part.inline_data.data:
                            if not timer_started:
                                timer_started = True
                                game_start_time = time.time()
                                if timer_task_handle:
                                    timer_task_handle.cancel()
                                timer_task_handle = asyncio.create_task(timer_task_loop())
                            # Send the raw PCM format directly back to the browser
                            await websocket.send_bytes(part.inline_data.data)
                        elif part.text:
                            if not timer_started:
                                timer_started = True
                                game_start_time = time.time()
                                if timer_task_handle:
                                    timer_task_handle.cancel()
                                timer_task_handle = asyncio.create_task(timer_task_loop())
                            await websocket.send_text(part.text)
                            
            with open("/tmp/error.log", "a") as f:
                f.write("run_live finished normally\n")
                
        except WebSocketDisconnect:
            pass
        except Exception as e:
            if not stop_event.is_set():
                import traceback
                print(f"REASON FOR DISCONNECT (downstream_task): {e}", file=sys.stderr)
                traceback.print_exc()
                import traceback
                with open("/tmp/error.log", "a") as f:
                    f.write(f"REASON FOR DISCONNECT: {e}\n")
                    f.write(traceback.format_exc() + "\n")
                try:
                    await websocket.send_text(f"{{{{ERROR}}}} {e}")
                except:
                    pass

    async def check_stop_task():
        """Monitors the global stop_event and closes the queue to gracefully end downstream."""
        await stop_event.wait()
        live_request_queue.close()

    up_t = asyncio.create_task(upstream_task())
    down_t = asyncio.create_task(downstream_task())
    stop_t = asyncio.create_task(check_stop_task())

    try:
        # Wait for either upstream (disconnect), downstream (ADK closed), or stop_event
        await asyncio.wait(
            [up_t, down_t, stop_t],
            return_when=asyncio.FIRST_COMPLETED
        )
    finally:
        live_request_queue.close()
        for t in [up_t, down_t, stop_t]:
            if not t.done():
                t.cancel()
        try:
            await websocket.close()
        except Exception:
            pass

app.mount("/", StaticFiles(directory="static", html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
