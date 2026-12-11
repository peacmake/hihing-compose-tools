// Loaded by the Platform fixture in an internal Docker network. The Platform
// fixture sees only vendor traffic from the actual private listeners.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
module.exports = async ({listen, vendor, marketHttp, instance, Platform, create, authorize, finish, pause, counts, phone}) => {
  await listen(18089, vendor, '0.0.0.0');
  await listen(18087, marketHttp);
  const direct = process.env.TEST_DIRECT === '1';
  process.env.MOBILE_OK_ROUTE_FILE = direct ? '/run/routes/route' : '/tmp/policy';
  process.env.MOBILE_OK_BRIDGE_SECRET = (await fs.readFile('/run/pilot-secret', 'utf8')).trim();
  process.env.MOBILE_OK_BRIDGE_URL = 'http://hihing-user-identity-bridge:8080';
  if (direct) {
    const env = (await fs.readFile('/run/platform.env', 'utf8')).trim().split('\n');
    for (const pair of env) {
      const split = pair.indexOf('=');
      process.env[pair.slice(0,split)] = pair.slice(split+1);
    }
    assert.equal(process.env.MOBILE_OK_PILOT_PHONES, phone);
  } else await fs.writeFile('/tmp/policy', 'bridge\n');
  const a = instance('legacy'), b = new Platform({});
  const change = async phase => {
    console.log('READY stage ' + phase);
    for (let i = 0; i < 200; i++) {
      if (await fs.stat('/tmp/stage-' + phase).catch(() => null)) return;
      await pause(200);
    }
    throw Error('phase transition timeout');
  };
  const pending = async (java = false) => {
    const issued = await create(a, '0');
    const sent = await create(b, '0');
    for (const tx of [issued,sent]) {
      assert(tx.auth.encryptMOKToken.startsWith(java ? 'hihing-mobile-ok-transaction-v1.' : 'hihing-market-mok-v1.'));
    }
    await authorize(a, sent);
    return [issued, sent];
  };
  const before = await pending();
  const relay = process.env.TEST_JAVA_RELAY === '1';
  await change(direct ? '3' : relay ? '2' : '1');
  for (const tx of before) await finish(b, tx);
  const during = await pending(direct);
  if (direct) {
    const saved = process.env.MOBILE_OK_INTERNAL_RELAY_SECRET;
    process.env.MOBILE_OK_INTERNAL_RELAY_SECRET = 'incorrect-synthetic-relay-authentication';
    await assert.rejects(new Platform({}).requestAuth(during[0].auth), {status:503});
    process.env.MOBILE_OK_INTERNAL_RELAY_SECRET = saved;
  }
  await finish(b, await create(a, '0'));
  process.env.MOBILE_OK_PILOT_PHONES = '01011111111';
  const other = new Platform({});
  await finish(other, await create(other, 'legacy'));
  process.env.MOBILE_OK_PILOT_PHONES = phone;
  await change(direct ? '2' : relay ? '1' : '0');
  for (const tx of during) await finish(a, tx);
  const restored = await create(b, '0');
  assert(restored.auth.encryptMOKToken.startsWith('hihing-market-mok-v1.'));
  await finish(a, restored);
  assert.deepEqual(counts, {create:7, auth:7, resend:7, verify:14});
  console.log('PASS existing and pending transactions, non-pilot legacy, wrong OTP, resend and exact counts');
};
