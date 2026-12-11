package com.hihing.mobileok;

import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.file.Path;
import java.time.Clock;

// Staging harness only. The production runtime image supplies all SDK, provider,
// HTTP dispatch, relay token and identity classes. No external network is attached.
public final class Stage2Fixture {
    public static void main(String[] args) throws Exception {
        String site = "https://mobile-ok-fixture.invalid";
        var env = System.getenv();
        if (!site.equals(env.get("MOBILE_OK_SITE_URL")) || !"development".equals(env.get("MOBILE_OK_PROVIDER_ENV"))
                || !"synthetic-test-only".equals(env.get("MOBILE_OK_KEY_PASSWORD"))
                || !"0".equals(env.get("MOBILE_OK_CRYPTO_ONLY"))) throw new IllegalStateException();
        var clock = Clock.systemUTC();
        var provider = new ClassicalMobileOk(Path.of("/synthetic/synthetic.dat"), "synthetic-test-only",
            site, URI.create("http://mobile-ok-fixture:18089"), clock);
        String secret = env.get("MOBILE_OK_INTERNAL_RELAY_SECRET");
        var service = new IdentityVerification(provider, new RelayTokens(secret, clock), site, "HIHING", clock);
        Main.createServer(new InetSocketAddress("0.0.0.0", 8080), secret, service, provider,
            env.get("MOBILE_OK_CRYPTO_SECRET"), false).start();
    }
}
