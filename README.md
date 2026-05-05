1) apt-get install python3 python3-venv ffmpeg espeak-ng git cmake build-essential curl
2) git clone --depth 1 https://github.com/ggerganov/whisper.cpp /opt/whisper.cpp
   cd /opt/whisper.cpp && cmake -B build && cd build && make -j$(nproc)
   wget https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.bin -P /opt/whisper.cpp/models
3) python3 -m venv /work/apigateway/.venv
4) scp /work/apigateway/audiosocket_full.py root@new.server.ip:/work/apigateway/
5) ```cat > /etc/systemd/system/audiosocket.service << EOF
  [Unit]
  Description=AudioSocket Server (AI Voice Agent)
  After=network-online.target
  [Service]
  Type=simple
  User=root
  ExecStart=/work/apigateway/.venv/bin/python3 /work/apigateway/audiosocket_full.py
  Restart=on-failure
  [Install]
  WantedBy=multi-user.target
  EOF
  systemctl enable audiosocket && systemctl start audiosocket```
  
