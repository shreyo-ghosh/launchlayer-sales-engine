import {createPublicKey, verify} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';

export function authenticate(keys, role, slot, envelope) {
  const roles = ['thor', 'pepper', 'iron_man', 'owner'];
  if (!roles.includes(role) || !keys || Object.keys(keys).sort().join(',') !== [...roles].sort().join(',')) throw Error('role');
  const pubs = roles.map(r => createPublicKey(keys[r]));
  if (pubs.some(k => k.asymmetricKeyType !== 'ed25519') ||
      new Set(pubs.map(k => k.export({format:'jwk'}).x)).size !== roles.length)
    throw Error('independent keys required');
  const bytes = Buffer.from(envelope.payload, 'base64');
  if (!verify(null, bytes, pubs[roles.indexOf(role)], Buffer.from(envelope.signature, 'base64')))
    throw Error('signature');
  const data = JSON.parse(bytes.toString('utf8'));
  if (data.role !== role || data.slot !== slot || data.scope !== 'owner-voice/v1')
    throw Error('binding');
  return data.votes;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const votes = authenticate(JSON.parse(process.env.VOICE_PUBLIC_KEYS),
    process.argv[2], process.argv[3], JSON.parse(readFileSync(0, 'utf8')));
  process.stdout.write(JSON.stringify(votes));
}

