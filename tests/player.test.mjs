import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const source = await readFile(new URL('../web/player.js', import.meta.url), 'utf8');
const {parseMediaId, cueAt, createSubtitleController} = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);

const mediaId='2a063ec3-f6fc-484d-8b17-5b7311107ccb';
test('media ID survives Telegram launch fragment parameters', () => {
  assert.equal(parseMediaId(`#media_id=${mediaId}`),mediaId);
  assert.equal(parseMediaId(`#media_id=${mediaId}&tgWebAppData=query_id%3Dvalue%26user%3Ddata&tgWebAppVersion=9.0`),mediaId);
  assert.equal(parseMediaId(`#tgWebAppData=query_id%3Dvalue&media_id=${mediaId}&tgWebAppPlatform=android`),mediaId);
});
test('media fragment rejects missing, malformed and duplicate IDs', () => {
  for(const hash of ['', '#', '#media_id=', '#media_id=../file', '#media_id=%ZZ', `#${mediaId}`,
    `#media_id=${mediaId}&media_id=${mediaId}`, '#tgWebAppData=anything', null, 123]) {
    assert.equal(parseMediaId(hash),null);
  }
});

const segments = [{start: 0.2, end: 1.5, text: 'Первая фраза'}, {start: 2, end: 3, text: 'Вторая фраза'}];
test('captions follow timestamps and leave silence empty', () => {
  for (const time of [-1, NaN, Infinity, 0, 1.5, 1.99, 3, 8]) assert.equal(cueAt(segments, time), '');
  assert.equal(cueAt(segments, .2), 'Первая фраза');
  assert.equal(cueAt(segments, 1.49), 'Первая фраза');
  assert.equal(cueAt(segments, 2.5), 'Вторая фраза');
  assert.equal(cueAt([], 2), '');
});
test('adjacent boundaries choose the new phrase', () => {
  assert.equal(cueAt([{start:0,end:1,text:'a'},{start:1,end:2,text:'b'}],1),'b');
});
test('overlaps prefer the later phrase', () => {
  assert.equal(cueAt([{start:0,end:2,text:'a'},{start:1,end:3,text:'b'}],1.2),'b');
});

function fixture() {
  const video = new EventTarget();
  Object.assign(video, {currentTime:.4, paused:false, ended:false, seeking:false, readyState:4});
  video.pause = () => { video.paused = true; video.dispatchEvent(new Event('pause')); };
  const documentRef = new EventTarget(); documentRef.hidden = false;
  const caption = {textContent:'old'};
  const callbacks = new Map(); let id = 0;
  const events = new Map();
  const telegram = {isActive:true,onEvent:(name,cb)=>events.set(name,cb),offEvent:name=>events.delete(name)};
  const controller = createSubtitleController({video,caption,segments,documentRef,telegram,
    requestFrame:cb=>{callbacks.set(++id,cb);return id;},cancelFrame:key=>callbacks.delete(key)});
  const emit = name => video.dispatchEvent(new Event(name));
  const tick = () => {const pending=[...callbacks.values()];callbacks.clear();pending.forEach(cb=>cb());};
  return {video,documentRef,caption,events,controller,callbacks,emit,tick};
}
test('media clock handles rate changes, seeking and replay', () => {
  const f=fixture();
  assert.equal(f.caption.textContent,'');
  f.emit('playing'); assert.equal(f.caption.textContent,'Первая фраза');
  f.video.currentTime=2.2;f.tick(); assert.equal(f.caption.textContent,'Вторая фраза');
  f.video.seeking=true;f.emit('seeking');assert.equal(f.caption.textContent,'');
  assert.equal(f.callbacks.size,0);
  f.video.currentTime=.5;f.video.seeking=false;f.emit('seeked');assert.equal(f.caption.textContent,'Первая фраза');
  f.video.ended=true;f.emit('ended');assert.equal(f.caption.textContent,'');
  f.video.currentTime=.2;f.video.ended=false;f.emit('playing');assert.equal(f.caption.textContent,'Первая фраза');
  f.controller.dispose();assert.equal(f.callbacks.size,0);assert.equal(f.events.size,0);
});
for (const event of ['pause','ended','waiting','seeking','error','emptied']) {
  test(`${event} immediately clears subtitles`,()=>{
    const f=fixture();f.emit('playing');f.emit(event);
    assert.equal(f.caption.textContent,'');assert.equal(f.callbacks.size,0);f.controller.dispose();
  });
}
test('hidden page and deactivated Mini App pause and clear', () => {
  const f=fixture(); f.emit('playing');
  f.documentRef.hidden=true;f.documentRef.dispatchEvent(new Event('visibilitychange'));
  assert.equal(f.caption.textContent,'');assert.equal(f.video.paused,true);
  f.documentRef.hidden=false;f.video.paused=false;f.emit('playing');
  f.events.get('deactivated')();assert.equal(f.caption.textContent,'');assert.equal(f.video.paused,true);
  f.video.paused=false;f.emit('playing');assert.equal(f.caption.textContent,'');
  f.events.get('activated')();f.emit('playing');assert.equal(f.caption.textContent,'Первая фраза');
  f.controller.dispose();
});
