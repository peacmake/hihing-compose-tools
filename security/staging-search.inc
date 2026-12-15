# HS nginx only. Keep URLs crawlable so old search listings can see noindex.
# merge also covers static locations which set Cache-Control themselves.
add_header_inherit merge;
add_header X-Robots-Tag "noindex, nofollow, noarchive, nosnippet" always;

location = /robots.txt {
    default_type text/plain;
    add_header Cache-Control "no-store" always;
    return 200 "User-agent: *\nDisallow: /api/\nDisallow: /control-board/\n";
}
location = /sitemap.xml { return 410; }

# Never forward a test path, query, login code or fragment to production.
# Exclude identity provider hosts, callbacks, APIs and all non-GET requests.
set $hs_landing "";
if ($host = tv-hs.hihing.co.kr) { set $hs_landing tv; }
if ($host = on-hs.hihing.co.kr) { set $hs_landing on; }
if ($host = www-hs.hihing.co.kr) { set $hs_landing www; }
if ($host = platform-hs.hihing.co.kr) { set $hs_landing www; }
if ($arg_hihingService = tv) { set $hs_landing tv; }
if ($arg_hihingService = square) { set $hs_landing on; }
if ($host !~ ^(tv|on|www|platform)-hs\.hihing\.co\.kr$) { set $hs_landing ""; }
if ($request_method != GET) { set $hs_landing ""; }
if ($uri ~* "^/(?:api(?:/|$)|_next/|[.]well-known/|socket[.]io/|tv-live/|auth/(?!login(?:[.]html)?/?$|join(?:[.]html)?/?$)|robots[.]txt$|sitemap[.]xml$)") {
    set $hs_landing "";
}
if ($http_referer !~* "^https?://(?:(?:www[.])?google[.](?:com|co[.]kr)|(?:(?:www|m|search|m[.]search|search[.]mobile)[.])?naver[.]com|(?:www[.])?bing[.]com|(?:m[.])?search[.]daum[.]net|(?:www[.])?duckduckgo[.]com)(?::[0-9]+)?(?:/|$)") {
    set $hs_landing "";
}
if ($hs_landing != "") {
    return 302 "https://$hs_landing.hihing.co.kr/#";
}

# Some in-app browsers omit Referer. Confirm before showing any credential form.
# This session cookie only dismisses the notice. It grants no authentication.
set $hs_notice 0;
if ($uri ~* "^/auth/(login|join)([.]html)?/?$") { set $hs_notice 1; }
if ($host !~ ^(www|platform)-hs\.hihing\.co\.kr$) { set $hs_notice 0; }
if ($request_method != GET) { set $hs_notice 0; }
if ($http_accept !~* text/html) { set $hs_notice 0; }
if ($cookie_hs_notice_seen = yes) { set $hs_notice 0; }
error_page 419 = /__hs_notice.html;
if ($hs_notice = 1) { return 419; }
location = /__hs_notice.html {
    internal;
    alias /etc/nginx/server.conf/staging-notice.html;
    default_type text/html;
    add_header Cache-Control "private, no-store" always;
    add_header Referrer-Policy "no-referrer" always;
}
