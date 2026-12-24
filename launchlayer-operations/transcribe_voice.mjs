import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

function check(ok, message) {
  if (!ok) throw new Error(message);
}

function stamp(ms) {
  return new Date(ms).toISOString().slice(11, 23).replace('.', ',');
}

const length = text => [...text].length;

// Whisper occasionally returns a token whose start and end are identical.
// Only coalesce it into an immediately adjacent timed word at that exact
// observed boundary. Preserve every raw token; never invent new timing, fill
// a gap, accept overlap, or silently discard an unanchored token.
export function coalesceZeroDurationWords(words, duration) {
  check(Number.isFinite(duration) && duration > 0 && duration <= 900, 'invalid duration');
  check(Array.isArray(words) && words.length, 'no speech detected');
  const out = [];
  let pending = null, previous = 0;
  function appendToPrevious() {
    const last = out.at(-1);
    check(last && last[1] === pending.time, 'unanchored zero-duration word timing');
    last[2] += pending.text;
    pending = null;
  }
  for (const item of words) {
    check(Array.isArray(item) && item.length === 3, 'invalid word timing');
    const [start, end, raw] = item;
    check(Number.isFinite(start) && Number.isFinite(end) && start >= previous &&
      end >= start && end <= duration, 'invalid word timing');
    check(typeof raw === 'string' && raw.trim() && !/[\r\n\x00]/.test(raw), 'invalid word');
    if (pending && pending.time !== start) appendToPrevious();
    if (start === end) {
      if (pending) pending.text += raw;
      else pending = {time:start, text:raw};
    } else {
      out.push([start, end, (pending?.text ?? '') + raw]);
      pending = null;
    }
    previous = end;
  }
  if (pending) appendToPrevious();
  check(out.length, 'no timed speech detected');
  return out;
}

export function captions(words, duration) {
  check(Number.isFinite(duration) && duration > 0 && duration <= 900, 'invalid duration');
  check(Array.isArray(words) && words.length, 'no speech detected');
  const cues = [];
  let cue, previous = 0;
  for (const [start, end, raw] of words) {
    const a = Math.round(start * 1000), b = Math.round(end * 1000);
    check(Number.isFinite(start) && Number.isFinite(end) && start >= previous &&
      end <= duration && a < b && b <= Math.floor(duration * 1000), 'invalid word timing');
    previous = end;
    check(typeof raw === 'string' && raw.trim() && !/[\r\n\x00]/.test(raw), 'invalid word');
    const text = raw.trim();
    check(length(text) <= 42, 'word exceeds 42 characters');
    if (cue && (a - cue.end >= 700 || b - cue.start > 6000 ||
        (cue.end - cue.start >= 1500 && /[.!?]$/.test(cue.lines.at(-1))))) cue = null;
    if (cue) {
      const joined = cue.lines.at(-1) + (/^\s/u.test(raw) ? ' ' : '') + text;
      if (length(joined) <= 42) cue.lines[cue.lines.length - 1] = joined;
      else if (cue.lines.length === 1) cue.lines.push(text);
      else cue = null;
    }
    if (!cue) {
      cue = { start: a, lines: [text] };
      cues.push(cue);
    }
    cue.end = b;
  }
  // Match the schema-2 renderer's plain SRT contract. Never silently rewrite speech.
  check(cues.length <= 600, 'too many caption cues for renderer');
  for (const {lines} of cues) {
    for (const line of lines) {
      check(!/[{}\\<>\x00-\x1f]/u.test(line), 'caption requires manual plain-text review');
    }
  }
  return cues.map(({start, end, lines}, i) =>
    [i + 1, stamp(start) + ' --> ' + stamp(end), ...lines, '', ''].join('\n')).join('');
}

function run(command, args, input) {
  const r = spawnSync(command, args, { input, timeout: input ? 3600000 : 120000,
    windowsHide: true, maxBuffer: 32 * 1024 * 1024 });
  const name = input ? 'Python' : command;
  check(r.error?.code !== 'ENOENT', 'missing executable: ' + name);
  const reason = input && r.stderr?.toString().trim().split('\n').at(-1);
  check(r.status === 0, reason && /^(missing Python dependency|local model loading or transcription failed): [\w.]+$/.test(reason)
    ? reason : name + ' failed');
  return r.stdout;
}

function recognize(audio, model, language) {
  const local = ['-v', 'error', '-protocol_whitelist', 'file,pipe'];
  const info = JSON.parse(run('ffprobe', [...local, '-select_streams', 'a',
    '-show_entries', 'stream=duration:format=duration', '-of', 'json', audio]));
  check(info.streams.length === 1, 'expected one audio stream');
  const duration = Number(info.streams[0].duration ?? info.format.duration);
  check(duration > 0 && duration <= 900, 'invalid audio duration');
  const pcm = run('ffmpeg', ['-nostdin', '-xerror', ...local, '-i', audio,
    '-map', '0:a:0', '-ar', '16000', '-ac', '1', '-f', 's16le', 'pipe:1']);
  check(pcm.length && pcm.length <= 900 * 32000, 'invalid decoded duration');
  const helper = fileURLToPath(new URL('./voice_words.py', import.meta.url));
  const words = JSON.parse(run(process.env.VOICE_PYTHON || 'python', ['-B', helper,
    model, ...(language ? [language] : [])], pcm));
  return { words, duration: Math.min(duration, pcm.length / 32000) };
}

function sha(file) {
  const hash = createHash('sha256'), buffer = Buffer.alloc(65536);
  const fd = fs.openSync(file, 'r');
  try {
    let n;
    while ((n = fs.readSync(fd, buffer))) hash.update(buffer.subarray(0, n));
    return hash.digest('hex');
  } finally { fs.closeSync(fd); }
}

export function generate(audio, model, output, language, infer = recognize) {
  audio = path.resolve(audio);
  model = path.resolve(model);
  const file = path.basename(audio), stat = fs.lstatSync(audio);
  check(/^[a-z0-9][a-z0-9_.-]{0,119}$/i.test(file) && /\.(wav|mp3|m4a|flac)$/i.test(file)
    && stat.isFile() && stat.size && stat.size <= 512 * 1024 ** 2, 'invalid voiceover');
  const regular = p => fs.statSync(p, {throwIfNoEntry:false})?.isFile() && fs.statSync(p).size;
  check((/\.pt$/i.test(model) && regular(model)) ||
    ['model.bin','config.json','tokenizer.json'].every(f => regular(path.join(model, f))),
    'missing or incomplete local Whisper model');
  check(!fs.existsSync(output), 'output already exists');
  const digest = sha(audio);
  const { words, duration } = infer(audio, model, language);
  const srt = captions(coalesceZeroDurationWords(words, duration), duration);
  check(Buffer.byteLength(srt, 'utf8') <= 128000, 'caption exceeds renderer size limit');
  check(sha(audio) === digest, 'voiceover changed');
  fs.mkdirSync(output, {mode:0o700});
  const target = path.join(output, 'captions.srt');
  const options = {flag:'wx', mode:0o600};
  fs.writeFileSync(target, srt, options);
  const manifest = { schema:1, voiceover:{file, sha256:digest},
    captions:{file:'captions.srt', sha256:sha(target)}, duration_seconds:duration,
    captions_verified:false, publication_authorized:false };
  fs.writeFileSync(path.join(output, 'captions.json'), JSON.stringify(manifest,null,2)+'\n', options);
  return manifest;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  try {
    check([5,6].includes(process.argv.length), 'usage: node transcribe_voice.mjs AUDIO MODEL NEW_DIRECTORY [LANGUAGE]');
    generate(...process.argv.slice(2));
    console.log('Captions generated. Human review required.');
  } catch (error) {
    console.error(error.code || error.message);
    process.exitCode = 1;
  }
}

