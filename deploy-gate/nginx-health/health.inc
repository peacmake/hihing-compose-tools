# Existing Docker probe. Do not serve status to the network, even with Host: localhost.
server {
    listen 80;
    server_name localhost;
    if ($remote_addr != 127.0.0.1) { return 421; }
    if ($server_addr != 127.0.0.1) { return 421; }
    location = / {
        access_log off;
        stub_status;
    }
    location / { return 421; }
}

server {
    listen 127.0.0.1:18082;
    server_name localhost;
    access_log off;
    location = /health { stub_status; }
    location / { return 404; }
}
