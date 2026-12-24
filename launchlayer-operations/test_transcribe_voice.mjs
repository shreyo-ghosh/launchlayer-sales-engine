import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { captions, coalesceZeroDurationWords, generate } from './transcribe_voice.mjs';

test('spoken repetitions, punctuation, technical terms and pauses', () => {
  const words = [[0,.2,' I'],[.2,.4,' I'],[.4,.8,' use'],[.8,1,' C++'],
    [1,1.2,'.'],[61.05,62,' SHA256']];
  assert.equal(captions(words,62),
    '1\n00:00:00,000 --> 00:00:01,200\nI I use C++.\n\n2\n00:01:01,050 --> 00:01:02,000\nSHA256\n\n');
});

test('two lines of 42, then a new cue using real word boundaries', () => {
  const term = 'x'.repeat(42);
  const srt = captions([0,1,2].map(i => [i,i+1,' '+term]),3);
  assert.ok(srt.includes(term+'\n'+term+'\n\n2\n00:00:02,000 --> 00:00:03,000'));
  assert.throws(() => captions([[0,1,term+'x']],1), /42/);
});

test('reject invalid, overlapping, sub-millisecond and out-of-range timestamps', () => {
  for (const [a,b] of [[-.1,1],[1,1],[1,.9],[NaN,1],[0,Infinity],[0,1.1],[0,.0001]])
    assert.throws(() => captions([[a,b,' word']],1), /timing/);
  assert.throws(() => captions([[0,.6,' a'],[.5,1,' b']],1), /timing/);
  for (const d of [0,NaN,Infinity,901]) assert.throws(() => captions([],d), /duration/);
  assert.throws(() => captions([],1), /speech/);
  assert.throws(() => captions([[0,1,'a\nb']],1), /word/);
});

test('renderer-incompatible markup and controls require review, not silent rewriting', () => {
  for (const word of ['{pod}', '<port>', 'C:\\path', 'a\tb'])
    assert.throws(() => captions([[0,1,word]],1), /manual plain-text review/);
  const words = Array.from({length:601}, (_,i) => [i*1.4,i*1.4+.2,' AWS']);
  assert.throws(() => captions(words, 900), /too many caption cues/);
});

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(),'caption-test-'));
  t.after(() => fs.rmSync(root,{recursive:true,force:true}));
  const paths = ['voice.wav','test.pt','result'].map(f => path.join(root,f));
  fs.writeFileSync(paths[0], 'fixture bytes');
  fs.writeFileSync(paths[1], 'placeholder');
  return paths;
}
const sample = () => ({duration:1, words:[[0,1,' AWS']]});

test('fixture handoff binds both exact files and refuses overwrite', t => {
  const [audio, model, out] = fixture(t);
  generate(audio,model,out,undefined,sample);
  const manifest = JSON.parse(fs.readFileSync(path.join(out,'captions.json')));
  const digest = p => createHash('sha256').update(fs.readFileSync(p)).digest('hex');
  assert.deepEqual(manifest.voiceover,{file:'voice.wav',sha256:digest(audio)});
  assert.equal(manifest.captions.sha256,digest(path.join(out,'captions.srt')));
  assert.equal(manifest.publication_authorized,false);
  assert.equal(manifest.captions_verified,false);
  assert.throws(() => generate(audio,model,out,undefined,sample), /exists/);
});

test('missing model, changed input and failed recognition leave no handoff', t => {
  const [audio,model,out] = fixture(t);
  assert.throws(() => generate(audio,model+'x',out), /missing/);
  assert.throws(() => generate(audio,model,out,undefined,() => {
    fs.appendFileSync(audio,'changed');
    return sample();
  }), /changed/);
  assert.throws(() => generate(audio,model,out,undefined,() => ({duration:1,words:[]})), /speech/);
  assert.equal(fs.existsSync(out),false);
});

test('missing media tool is explicit', t => {
  const paths = fixture(t);
  const saved = process.env.PATH;
  try {
    process.env.PATH = path.dirname(paths[0]);
    assert.throws(() => generate(...paths), /missing executable: ffprobe/);
  } finally { process.env.PATH = saved; }
});



test('coalesce exact zero-duration tokens into next or previous observed boundary', () => {
  const words = [[0,.5,' Intro'],[.7,.7,' A'],[.7,.7,' real'],
    [.7,1,' test'],[1,1,'.'],[1.4,1.7,' Done'],[1.7,1.7,'!']];
  const fixed = coalesceZeroDurationWords(words,2);
  assert.deepEqual(fixed,[[0,.5,' Intro'],[.7,1,' A real test.'],[1.4,1.7,' Done!']]);
  assert.equal(fixed.map(w=>w[2]).join(''),words.map(w=>w[2]).join(''));
  assert.ok(captions(fixed,2).includes('A real test.'));
});

test('unanchored zeros and invalid timing stay fail closed', () => {
  assert.throws(()=>coalesceZeroDurationWords([[0,.2,' a'],[.5,.5,' b'],[.7,1,' c']],1),/unanchored/);
  assert.throws(()=>coalesceZeroDurationWords([[0,.5,' a'],[.4,.4,' b']],1),/timing/);
  assert.throws(()=>coalesceZeroDurationWords([[.2,.2,' a']],1),/timing/);
  assert.throws(()=>captions(coalesceZeroDurationWords([[0,.0001,' a']],1),1),/timing/);
});

test('generate preserves recognized zero-duration tokens in exact SRT manifest', t => {
  const [audio,model,out]=fixture(t);
  generate(audio,model,out,undefined,()=>({duration:1,words:[[0,0,' A'],[0,.5,' test'],[.5,1,' word']]}));
  const text=fs.readFileSync(path.join(out,'captions.srt'),'utf8');
  assert.ok(text.includes('A test word'));
  assert.equal(JSON.parse(fs.readFileSync(path.join(out,'captions.json'))).captions_verified,false);
});
