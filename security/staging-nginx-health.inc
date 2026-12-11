# nginx mirrors its own status only. Never proxy an app request over plain HTTP.
server {
    listen 80;
    server_name hihing-platform-api hihing-i-bff hihing-o-bff hihing-chatbot;
    location = /health {
        if ($host != hihing-platform-api) { return 421; }
        if ($request_method != GET) { return 421; }
        if ($request_uri != /health) { return 421; }
        if ($stage_api_mesh_peer != 1) { return 421; }
        if ($remote_addr != $server_addr) { return 421; }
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
