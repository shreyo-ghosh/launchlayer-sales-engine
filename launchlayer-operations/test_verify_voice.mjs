import {generateKeyPairSync, sign} from 'node:crypto';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {authenticate} from './verify_voice.mjs';

test('verify signed slot and reject substitution, replay and shared keys', () => {
  const keys = {};
  const pair = generateKeyPairSync('ed25519');
  for (const role of ['thor', 'owner', 'pepper', 'iron_man']) {
    const key = role === 'thor' ? pair : generateKeyPairSync('ed25519');
    keys[role] = key.publicKey.export({type:'spki', format:'pem'});
  }
  const data = Buffer.from(JSON.stringify({scope:'owner-voice/v1', role:'thor', slot:'a', votes:{x:1}}));
  const msg = {payload:data.toString('base64'), signature:sign(null,data,pair.privateKey).toString('base64')};
  assert.deepEqual(authenticate(keys,'thor','a',msg), {x:1});
  assert.throws(() => authenticate(keys,'thor','b',msg));
  assert.throws(() => authenticate(keys,'owner','a',msg));
  assert.throws(() => authenticate(keys,'thor','a',{...msg,payload:'e30='}));
  assert.throws(() => authenticate({...keys,iron_man:keys.thor},'thor','a',msg));
  const {iron_man, ...missing} = keys;
  assert.throws(() => authenticate(missing,'thor','a',msg));
  assert.throws(() => authenticate({...keys,owner:keys.thor},'thor','a',msg));
});

