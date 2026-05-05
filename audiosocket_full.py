#!/usr/bin/env python3
"""
AudioSocket AI Server - Fixed TTS playback timing
"""

import socket, struct, subprocess, json, threading, io, logging, time, os
from threading import Thread

HOST = "0.0.0.0"
PORT = 9092

MSG_HANGUP = 0x00
MSG_UUID = 0x01
MSG_AUDIO = 0x10

SAMPLE_RATE = 8000
FRAME_SIZE = 320
FRAME_DURATION = 0.020  # 20ms per frame

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("audiosocket-full")

class AudioSocketFull(Thread):
    def __init__(self, conn, addr):
        super().__init__()
        self.conn = conn
        self.addr = addr

    def send_audio(self, audio_data):
        """Send 320-byte audio frame with proper timing"""
        if len(audio_data) < FRAME_SIZE:
            audio_data = audio_data + b'\x00' * (FRAME_SIZE - len(audio_data))
        else:
            audio_data = audio_data[:FRAME_SIZE]

        header = struct.pack('B', MSG_AUDIO) + struct.pack('>H', FRAME_SIZE)
        self.conn.sendall(header + audio_data)

    def transcribe_audio(self, audio_bytes):
        """Transcribe using Whisper.cpp"""
        try:
            temp_wav = "/tmp/stt_input.wav"

            # Write WAV file
            with open(temp_wav, "wb") as f:
                f.write(b'RIFF')
                f.write(struct.pack('<I', len(audio_bytes) + 36))
                f.write(b'WAVE')
                f.write(b'fmt ')
                f.write(struct.pack('<I', 16))
                f.write(struct.pack('<H', 1))  # PCM
                f.write(struct.pack('<H', 1))  # Mono
                f.write(struct.pack('<I', SAMPLE_RATE))
                f.write(struct.pack('<I', SAMPLE_RATE * 2))
                f.write(struct.pack('<H', 2))  # Block align
                f.write(struct.pack('<H', 16))  # Bits per sample
                f.write(b'data')
                f.write(struct.pack('<I', len(audio_bytes)))
                f.write(audio_bytes)

            # Run Whisper
            result = subprocess.run([
                "/opt/whisper.cpp/build/bin/whisper-cli",
                "-m", "/opt/whisper.cpp/models/ggml-tiny.bin",
                "-f", temp_wav,
                "-l", "ru",
                "-otxt", "/tmp/stt_output.txt"
            ], capture_output=True, text=True, timeout=30)

            # Whisper creates both requested file and .wav.txt file
            for txt_file in ["/tmp/stt_output.txt", "/tmp/stt_input.wav.txt"]:
                if os.path.exists(txt_file):
                    with open(txt_file, "r") as f:
                        return f.read().strip()
            return ""
        except Exception as e:
            logger.error(f"Transcribe error: {e}")
            return ""

    def get_llm_response(self, text):
        """Get response from Ollama"""
        try:
            result = subprocess.run([
                "curl", "-s", "--max-time", "15",
                "http://192.168.3.151:11434/api/generate",
                "-d", json.dumps({
                    "model": "minimax-m2:cloud",
                    "prompt": text,
                    "stream": False
                })
            ], capture_output=True, text=True)

            if result.returncode == 0:
                response = json.loads(result.stdout)
                return response.get("response", "").strip()
        except Exception as e:
            logger.error(f"LLM error: {e}")
        return "Не понял."

    def tts_audio(self, text):
        """Generate audio using espeak-ng"""
        try:
            temp_wav = "/tmp/tts_output.wav"
            temp_pcm = "/tmp/tts_8k.pcm"

            subprocess.run([
                "espeak-ng",
                "-v", "ru",
                "-w", temp_wav,
                text[:200]
            ], check=True, timeout=5)

            subprocess.run([
                "ffmpeg", "-y", "-i", temp_wav,
                "-ar", str(SAMPLE_RATE),
                "-ac", "1",
                "-f", "s16le",
                temp_pcm
            ], check=True, capture_output=True, timeout=3)

            with open(temp_pcm, "rb") as f:
                return f.read()
        except Exception as e:
            logger.error(f"TTS error: {e}")
        return b''

    def run(self):
        self.conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        try:
            # Read UUID
            header = self.conn.recv(3)
            if len(header) < 3:
                return

            msg_type = header[0]
            payload_length = struct.unpack('>H', header[1:3])[0]
            payload = self.conn.recv(payload_length)

            if msg_type == MSG_UUID and len(payload) == 16:
                logger.info(f"📞 UUID: {payload.hex()}")

            audio_buffer = io.BytesIO()
            in_speech = False
            silence_frames = 0
            frame_count = 0

            while True:
                header = self.conn.recv(3)
                if len(header) < 3:
                    break

                msg_type = header[0]
                payload_length = struct.unpack('>H', header[1:3])[0]
                payload = self.conn.recv(payload_length)
                frame_count += 1

                if msg_type == MSG_HANGUP:
                    logger.info(f"📞 Hangup after {frame_count} frames")
                    break

                if msg_type == MSG_AUDIO:
                    samples = struct.unpack('>' + 'h' * (len(payload)//2), payload)
                    energy = sum(abs(s) for s in samples) / len(samples)

                    SPEECH_THRESHOLD = 5000
                    SILENCE_FRAMES_LIMIT = 100

                    if energy > SPEECH_THRESHOLD:
                        in_speech = True
                        silence_frames = 0
                        audio_buffer.write(payload)
                        logger.info(f"🎤 Speech frame {frame_count}, Energy={energy:.0f}")
                    elif in_speech:
                        silence_frames += 1
                        audio_buffer.write(payload)
                        logger.info(f"⏸️ Silence {silence_frames}/100")

                        if silence_frames >= SILENCE_FRAMES_LIMIT:
                            audio_data = audio_buffer.getvalue()
                            if len(audio_data) > 16000:  # At least 2 seconds
                                logger.info(f"🔄 Processing {len(audio_data)} bytes")

                                text = self.transcribe_audio(audio_data)
                                logger.info(f"📝 Transcribed: {text}")

                                if text:
                                    response = self.get_llm_response(text)
                                    logger.info(f"🧠 Response: {response}")

                                    response_audio = self.tts_audio(response)
                                    if response_audio:
                                        logger.info(f"🔊 Playing {len(response_audio)} bytes ({len(response_audio)/8000:.2f}s)")

                                        # Stream response audio with EXACT timing
                                        for i in range(0, len(response_audio), FRAME_SIZE):
                                            chunk = response_audio[i:i+FRAME_SIZE]
                                            self.send_audio(chunk)
                                            # Critical: add 20ms delay for real-time playback
                                            time.sleep(FRAME_DURATION)

                            in_speech = False
                            silence_frames = 0
                            audio_buffer = io.BytesIO()

        except Exception as e:
            logger.error(f"Session error: {e}")

        finally:
            self.conn.close()
            logger.info(f"🔌 Closed: {self.addr}")

def main():
    logger.info("=" * 70)
    logger.info("🤖 AudioSocket AI Server (Whisper + Ollama + eSpeak)")
    logger.info(f"🔌 {HOST}:{PORT}")
    logger.info("=" * 70)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((HOST, PORT))
        s.listen(5)
        logger.info(f"✅ Listening")

        while True:
            conn, addr = s.accept()
            logger.info(f"🔗 Connected: {addr}")
            handler = AudioSocketFull(conn, addr)
            handler.daemon = True
            handler.start()

if __name__ == "__main__":
    main()
