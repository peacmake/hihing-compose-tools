// Loaded by the Platform fixture in an internal Docker network. The Platform
// route stays on Bridge ("0" in the HTTP fixture) throughout both SDK phases.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
module.exports = async ({listen, vendor, marketHttp, instance, Platform, create, authorize, finish, pause, counts, phone}) => {
  await listen(18089, vendor, '0.0.0.0');
  await listen(18087, marketHttp);
  process.env.MOBILE_OK_ROUTE_FILE = '/tmp/policy';
  process.env.MOBILE_OK_BRIDGE_SECRET = (await fs.readFile('/run/pilot-secret', 'utf8')).trim();
  process.env.MOBILE_OK_BRIDGE_URL = 'http://hihing-user-identity-bridge:8080';
  const a = instance('legacy'), b = new Platform({});
  await fs.writeFile('/tmp/policy', 'bridge\n');
  const change = async phase => {
    console.log('READY stage ' + phase);
    for (let i = 0; i < 200; i++) {
      if (await fs.stat('/tmp/stage-' + phase).catch(() => null)) return;
      await pause(200);
    }
    throw Error('phase transition timeout');
  };
  const pending = async () => {
    const issued = await create(a, '0');
    const sent = await create(b, '0');
    await authorize(a, sent);
    return [issued, sent];
  };
  const before = await pending();
  const relay = process.env.TEST_JAVA_RELAY === '1';
  await change(relay ? '2' : '1');
  for (const tx of before) await finish(b, tx);
  const during = await pending();
  await finish(b, await create(a, '0'));
  process.env.MOBILE_OK_PILOT_PHONES = '01011111111';
  const other = new Platform({});
  await finish(other, await create(other, 'legacy'));
  process.env.MOBILE_OK_PILOT_PHONES = phone;
  await change(relay ? '1' : '0');
  for (const tx of during) await finish(a, tx);
  await finish(a, await create(b, '0'));
  assert.deepEqual(counts, {create:7, auth:7, resend:7, verify:14});
  console.log('PASS existing and pending transactions, non-pilot legacy, wrong OTP, resend and exact counts');
};
