// Exercise the deployed Platform module with multiple synthetic identities and live internal listeners.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');

module.exports = async ({listen, vendor, marketHttp, instance, Platform, create, authorize, finish,
                         pause, counts, phone, selectPhone, logs}) => {
  await listen(18089, vendor, '0.0.0.0');
  await listen(18087, marketHttp);
  const file = '/run/routes/route';
  process.env.MOBILE_OK_ROUTE_FILE = file;
  process.env.MOBILE_OK_BRIDGE_URL = 'http://hihing-user-identity-bridge:8080';
  for (const pair of (await fs.readFile('/run/platform.env','utf8')).trim().split('\n')) {
    const i = pair.indexOf('=');
    process.env[pair.slice(0,i)] = pair.slice(i+1);
  }
  const pilot = phone, other = '01011111111', third = '01022222222';
  assert.equal(process.env.MOBILE_OK_PILOT_PHONES, pilot);
  const apps = [instance('legacy'), new Platform({}), new Platform({}), new Platform({})];
  let slot = 0;
  const next = () => apps[slot++ % apps.length];
  const change = async (step, policy) => {
    console.log('READY stage ' + step);
    for (let i = 0; i < 300; i++) {
      if (await fs.stat('/tmp/stage-' + step).catch(() => null)) {
        assert.equal((await fs.readFile(file,'utf8')).trim(), policy);
        for (const app of apps) {
          for (const number of [pilot,other,third]) {
            const expected = policy === 'java-all' || (policy === 'java' && number === pilot) ? 'java' : 'market';
            assert.equal(await app.issuanceRoute(number), expected);
          }
        }
        return;
      }
      await pause(200);
    }
    throw Error('gate timeout');
  };
  const issue = async (number, owner, pending = false) => {
    selectPhone(number);
    const tx = await create(next(),owner === 'market' ? 'legacy' : '0');
    const token = tx.auth.encryptMOKToken;
    assert.equal(token.startsWith('hihing-mobile-ok-transaction-v1.'),owner === 'java');
    assert.equal(token.startsWith('hihing-market-mok-v1.'),owner === 'bridge');
    if (pending) await authorize(next(),tx);
    return {number,tx};
  };
  const complete = async (...items) => {
    for (const item of items) {
      selectPhone(item.number);
      await finish(next(),item.tx);
    }
  };
  const bridge = [await issue(pilot,'bridge'),await issue(pilot,'bridge',true)];
  await change('3','java');
  const old = [await issue(other,'market'), await issue(third,'market',true), await issue(pilot,'java',true)];
  await change('all','java-all');
  await complete(...bridge,...old);
  const live = [await issue(other,'java'), await issue(third,'java',true)];
  await complete(await issue(pilot,'java'));
  const before = {...counts};
  const key = process.env.MOBILE_OK_INTERNAL_RELAY_SECRET;
  process.env.MOBILE_OK_INTERNAL_RELAY_SECRET = 'deliberately-invalid-synthetic-credential';
  await assert.rejects(new Platform({}).requestAuth(live[0].tx.auth),{status:503});
  process.env.MOBILE_OK_INTERNAL_RELAY_SECRET = key;
  assert.deepEqual(counts,before);
  await change('pilot','java');
  await complete(...live,await issue(other,'market'),await issue(pilot,'java'));
  await change('again','java-all');
  const inflight = [await issue(other,'java',true),await issue(third,'java')];
  await change('market','market');
  await complete(...inflight,await issue(pilot,'market'),await issue(other,'market'));
  assert.deepEqual(counts,{create:14,auth:14,resend:14,verify:28});
  for (const kind of ['create ok','auth accepted','resend accepted','verify rejected','verify ok']) {
    assert.equal(logs.filter(l=>l.includes('[Mobile-OK stage3] '+kind)).length,7);
  }
  assert(!logs.some(l=>[pilot,other,third,'fixture-ci','fixture-di','합성데이터','123456'].some(v=>l.includes(v))));
  console.log('PASS existing and pending on all three owners, rollout, pilot restore, full rollback, exact counts');
};
