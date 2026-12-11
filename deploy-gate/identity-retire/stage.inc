        # Only the direct staging server may reach the four relay operations.
        location ~ ^/_hs/api/identity-verification/(create|auth|resend|verify)$ {
            if ($realip_remote_addr != 211.181.47.202) { return 403; }
            if ($request_method != POST) { return 405; }
            if ($args != "") { return 400; }
            allow 211.181.47.202;
            deny all;
            access_log off;
            error_log /dev/stderr crit;
            client_max_body_size 16k;
            client_body_timeout 5s;
            proxy_http_version 1.1;
            proxy_pass_request_headers off;
            proxy_set_header Host hihing-user-identity;
            proxy_set_header Connection close;
            proxy_set_header Authorization $http_authorization;
            proxy_set_header Content-Type application/json;
            proxy_next_upstream off;
            proxy_connect_timeout 1s;
            proxy_read_timeout 16s;
            proxy_pass http://identity_java_prod;
        }
        location /_hs/ { return 404; }
