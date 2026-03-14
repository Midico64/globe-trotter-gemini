# 🌍 Globe Trotter: Live Voice Guesser
**Gemini Live Agent Challenge 2026 Submission**

Globe Trotter is an immersive, hands-free guessing game that pushes the boundaries of voice-first interaction. Built with the **Google Agent Development Kit (ADK)** and the **Gemini 3.1 Flash** model, this agent moves beyond the "text box" to provide a proactive, conversational experience.

## 🚀 Key Features
- **Gemini 3.1 Flash Integration:** Leverages the latest model for high-speed reasoning and proactive "Thinking" interjections.
- **Proactive Engagement:** The agent doesn't just wait for input; it encourages the player with phrases like "I'm close!" or "Give me another hint!" to eliminate "dead air."
- **Mobile Optimized:** Custom audio-handling logic allows for a seamless experience on mobile browsers (Safari/Chrome).
- **Automated Session Management:** Implemented custom WebSocket teardown to ensure consistent performance over multiple rounds.

## 🛠️ Technical Stack
- **Model:** Gemini 3.1 Flash
- **Framework:** Google Agent Development Kit (ADK)
- **Backend:** Python / FastAPI
- **Frontend:** Vanilla JS / HTML5 (optimized for mobile audio contexts)
- **Deployment:** Google Cloud Run

## 📁 Project Structure
- `main.py`: The core FastAPI server handling WebSocket routing and the ADK lifecycle.
- `agents/guesser_voice.py`: Custom agent instructions and personality logic.
- `static/app_v2.js`: Frontend logic for WebSocket streaming and UI synchronization.
- `static/index.html`: The "Mission Briefing" UI and game dashboard.

## 🧠 Mission Statement
As a real estate entrepreneur transitioning into the AI sector, I built Globe Trotter to prove that AI can be an engaging, active partner. By overcoming technical hurdles in mobile WebSockets and audio latency, this project demonstrates a future where technology communicates as naturally as a human.
