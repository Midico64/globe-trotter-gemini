// Web Audio API context
let audioContext;
let ws;
let pollingInterval;
let isPlaying = false;

// DOM Elements
const startBtn = document.getElementById('start-btn');
const skipBtn = document.getElementById('skip-btn');
const activeWordEl = document.getElementById('active-word');
const timerEl = document.getElementById('timer');
const scoreEl = document.getElementById('score');
const statusEl = document.getElementById('status');
const hintTextEl = document.getElementById('hint-text');

// Audio Processing Constants
const SAMPLE_RATE = 16000;
const BUFFER_SIZE = 512;

startBtn.addEventListener('click', async () => {
    try {
        if (ws) {
            ws.close();
            ws = null;
        }
        isPlaying = false;
        clearInterval(pollingInterval);

        startBtn.textContent = 'Connecting...';
        statusEl.textContent = 'Initializing game...';
        startBtn.disabled = true;

        // 1. Initialize AudioContext if needed (Must happen exactly at gesture start)
        if (!audioContext) {
            audioContext = new (window.AudioContext || window.webkitAudioContext)({
                sampleRate: SAMPLE_RATE
            });
        }
        if (audioContext.state === 'suspended') {
            await audioContext.resume();
        }

        // Wait strictly to ensure the context is natively running before querying devices
        while (audioContext.state !== 'running') {
            await new Promise(r => setTimeout(r, 50));
        }

        // 2. Get Microphone Access
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });

        // 3. Call POST /api/start
        const response = await fetch('/api/start', { method: 'POST' });
        const result = await response.json();

        if (result.error) {
            statusEl.textContent = `Error: ${result.error}`;
            startBtn.disabled = false;
            return;
        }

        // 4. Setup Audio Graph and determine optimal MIME type
        let selectedMimeType = 'audio/pcm;rate=16000';
        let mediaRecorder;

        try {
            const source = audioContext.createMediaStreamSource(stream);
            const processor = audioContext.createScriptProcessor(BUFFER_SIZE, 1, 1);

            source.connect(processor);
            processor.connect(audioContext.destination);

            processor.onaudioprocess = (e) => {
                if (ws && ws.readyState === WebSocket.OPEN && isPlaying) {
                    const inputData = e.inputBuffer.getChannelData(0);
                    const pcm16 = new Int16Array(inputData.length);
                    for (let i = 0; i < inputData.length; i++) {
                        const s = Math.max(-1, Math.min(1, inputData[i]));
                        pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
                    }
                    ws.send(pcm16.buffer);
                }
            };
            console.log("Audio capture initialized via ScriptProcessor.");
        } catch (audioFallbackError) {
            console.warn("CSP blocked ScriptProcessor. Launching native MediaRecorder.", audioFallbackError);

            selectedMimeType = 'audio/webm';
            if (!MediaRecorder.isTypeSupported(selectedMimeType)) {
                selectedMimeType = 'audio/mp4';
            }

            mediaRecorder = new MediaRecorder(stream, { mimeType: selectedMimeType });
            mediaRecorder.ondataavailable = async (e) => {
                if (ws && ws.readyState === WebSocket.OPEN && isPlaying && e.data.size > 0) {
                    ws.send(e.data); // Streams natively configured browser-level packets
                }
            };
            mediaRecorder.start(100);
        }

        // 5. Setup WebSocket securely with Resilient Connection Architecture
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        let reconnectAttempts = 0;
        let pingInterval;

        function connectWebSocket() {
            const socket = new WebSocket(`${protocol}//${window.location.host}/ws/audio`);
            ws = socket;
            ws.binaryType = 'arraybuffer';

            ws.onopen = () => {
                // Instantly align Cloud Run logic and strict MIME type bindings
                ws.send(JSON.stringify({ type: "start", mimeType: selectedMimeType }));

                pingInterval = setInterval(() => {
                    if (ws.readyState === WebSocket.OPEN) {
                        ws.send(JSON.stringify({ type: "ping" }));
                    }
                }, 10000);
                reconnectAttempts = 0;
            };

            let nextPlayTime = audioContext.currentTime;

            ws.onmessage = async (event) => {
                if (typeof event.data === 'string') {
                    if (event.data.includes('connection_established')) {
                        console.log("Server Handshake Acknowledged. Link Secure.");
                        return;
                    }
                    if (event.data.includes('{{ERROR}}')) {
                        statusEl.textContent = `API Disconnect: ${event.data.replace('{{ERROR}}', '')}`;
                        clearInterval(pingInterval);
                        ws.close();
                        isPlaying = false;
                        return;
                    }
                    if (event.data.includes('SIGNAL_CORRECT_GUESS')) {
                        statusEl.textContent = 'AI guessed correctly! Celebrating...';
                        // Wait 3 seconds to let the AI finish its out-loud celebration before the queue interrupts it.
                        setTimeout(() => skipBtn.click(), 3000);
                    }
                    return;
                }

                const arrayBuffer = event.data;
                const audioData = new Int16Array(arrayBuffer);

                const float32Array = new Float32Array(audioData.length);
                for (let i = 0; i < audioData.length; i++) {
                    float32Array[i] = audioData[i] / 32768.0;
                }

                const audioBuffer = audioContext.createBuffer(1, float32Array.length, 24000);
                audioBuffer.getChannelData(0).set(float32Array);

                const sourceNode = audioContext.createBufferSource();
                sourceNode.buffer = audioBuffer;
                sourceNode.connect(audioContext.destination);

                const delay = nextPlayTime - audioContext.currentTime;
                const startTime = delay > 0 ? nextPlayTime : audioContext.currentTime;

                sourceNode.start(startTime);
                nextPlayTime = startTime + audioBuffer.duration;
            };

            ws.onclose = async () => {
                clearInterval(pingInterval);
                if (isPlaying) {
                    if (reconnectAttempts < 3) {
                        reconnectAttempts++;
                        console.warn(`WebSocket Drop. Attempting instant reconnect ${reconnectAttempts}/3...`);
                        connectWebSocket();
                        return;
                    }

                    try {
                        const stateResponse = await fetch('/api/state');
                        const data = await stateResponse.json();
                        if (data.is_game_over || data.remaining_time <= 0) {
                            stopGame(true, data.user_score);
                            return;
                        }
                    } catch (e) { }

                    stopGame();
                    statusEl.textContent = 'Disconnected. Connection lost.';
                }
            };
        }

        connectWebSocket();

        // 6. Start Polling and state loop
        isPlaying = true;
        skipBtn.disabled = false;
        pollGameState();
        pollingInterval = setInterval(pollGameState, 1000);

        statusEl.textContent = 'Game Active - Start Describing!';
        setTimeout(() => {
            if (startBtn) startBtn.textContent = 'Start Game';
        }, 3000);

    } catch (err) {
        console.error('Failed to start game:', err);
        statusEl.textContent = 'Failed to connect. Make sure server is running and microphone permission is accepted.';
        startBtn.disabled = false;
    }
});

skipBtn.addEventListener('click', async () => {
    try {
        statusEl.textContent = 'Skipping to next word...';
        skipBtn.disabled = true;
        const response = await fetch('/api/skip', { method: 'POST' });
        const result = await response.json();

        if (result.error) {
            console.error('Skip failed:', result.error);
        }

        setTimeout(() => {
            skipBtn.disabled = false;
            if (isPlaying) statusEl.textContent = 'Game Active - Start Describing!';
        }, 1000);
    } catch (err) {
        console.error('Skip request error:', err);
        skipBtn.disabled = false;
    }
});

async function pollGameState() {
    if (!isPlaying) return;
    try {
        const response = await fetch('/api/state');
        const data = await response.json();

        if (data.active_word) {
            activeWordEl.textContent = data.active_word.toUpperCase();
        }

        if (data.hint) {
            hintTextEl.textContent = data.hint;
            hintTextEl.style.display = 'block';
        } else {
            hintTextEl.style.display = 'none';
        }

        scoreEl.textContent = data.user_score;
        timerEl.textContent = data.remaining_time;

        if (data.is_game_over || data.remaining_time <= 0) {
            stopGame(true, data.user_score);
        }
    } catch (err) {
        console.error('Polling error:', err);
    }
}

function stopGame(naturalEnd = false, finalScore = 0) {
    isPlaying = false;
    clearInterval(pollingInterval);

    if (ws && ws.readyState === WebSocket.OPEN) {
        ws.close();
    }

    startBtn.disabled = false;
    skipBtn.disabled = true;

    if (naturalEnd) {
        statusEl.textContent = `Game Over! Final Score: ${finalScore}`;
        activeWordEl.textContent = "TIME'S UP!";
        hintTextEl.style.display = 'none';
    } else {
        statusEl.textContent = 'Disconnected.';
    }
}

// Mobile Modal Logic
const infoBtn = document.getElementById('info-btn');
const infoModal = document.getElementById('info-modal');
const closeModal = document.getElementById('close-modal');

if (infoBtn && infoModal && closeModal) {
    infoBtn.addEventListener('click', () => {
        infoModal.style.display = 'flex';
    });

    closeModal.addEventListener('click', () => {
        infoModal.style.display = 'none';
    });

    window.addEventListener('click', (e) => {
        if (e.target === infoModal) {
            infoModal.style.display = 'none';
        }
    });
}
