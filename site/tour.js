import { clips } from './audio/peaks.js';

const $ = selector => document.querySelector(selector);
const book = $('#notebook');
const lanes = $('#takes');
const extra = $('#follow-up');
const tour = $('#tour-toggle');
const listen = $('#listen');
const steps = [...book.querySelectorAll('[data-scene]')];
const motion = matchMedia('(prefers-reduced-motion: reduce)');
const icon = name => '<svg class="ic" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
const labels = {original:'Chatterbox', heart:'Kokoro', slower:'Agent take', light:'Kokoro'};
const firstPair = ['original','heart'];
const favorites = new Set();
const lengths = {run:2700, note:3000, edit:4200, more:2700, blind:3000};
let scene = 'run';
let pair = firstPair;
let hidden = false;
let auto = !motion.matches;
let elapsed = 0;
let previous = 0;
let visible = false;
let timer;
const exampleNote = 'Give “sun” a little more space.';
let note = exampleNote;
const editLabel = () => note===exampleNote ? 'See agent edit' : 'View example';

// Keep the hand-drawn thread pattern separate from the real sample envelopes.
function surface(canvas) {
  const ratio = Math.min(2,window.devicePixelRatio || 1);
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio,ratio);
  return {ctx,w,h};
}

function ribbons() {
  const {ctx,w,h} = surface($('#ribbons'));
  const mobile = w <= 680;
  const top = book.offsetTop;
  const depth = mobile ? 130 : Math.min(340,w*.255);
  for (const side of [0,1]) {
    ctx.save();
    if (side) {ctx.translate(w,0);ctx.scale(-1,1);}
    const span = mobile ? w*.5 : Math.min(w*.46, (w-book.offsetWidth)*.5+315);
    const fade = ctx.createLinearGradient(0,0,span,0);
    const ink = side ? '250,108,51' : '111,72,245';
    const alpha = mobile ? .42 : .7;
    fade.addColorStop(0,'rgba('+ink+','+alpha+')');
    fade.addColorStop(.48,'rgba('+ink+','+alpha*.73+')');
    fade.addColorStop(1,'rgba('+ink+',0)');
    ctx.strokeStyle = fade;
    ctx.lineWidth = mobile ? .72 : 1;
    for (let j=0;j<43;j++) {
      const k = j/42;
      ctx.beginPath();
      for (let x=-3;x<=span;x+=2) {
        const t=x/span;
        const phase = (side ? .72 : -.19) + k*2.12;
        const amp = (.45 + .29*Math.cos(4.8*t+phase))*(1-t*.85);
        const dy = Math.sin(t*9.8+phase)*amp + (k-.5)*(.46+.34*Math.cos(8*t));
        const y=top+depth*(mobile ? .15 : .19)+dy*depth+(side ? 1 : -1)*Math.cos(t*7)*depth*.09;
        ctx.lineTo(x,y);
      }
      ctx.stroke();
    }
    ctx.restore();
  }
}

function drawWave(canvas) {
  const {ctx,w,h} = surface(canvas);
  if (!w) return;
  const data = clips[canvas.closest('[data-clip]').dataset.clip].peaks;
  ctx.strokeStyle = getComputedStyle(canvas).color;
  ctx.lineWidth = w>320 ? 2.4 : 1.9;
  ctx.lineCap = 'round';
  const bars = Math.floor(w/(w>320 ? 4.2 : 3.5));
  ctx.beginPath();
  for(let i=0;i<bars;i++) {
    const x=(i+.5)*w/bars;
    const size = Math.max(...data.slice(Math.floor(i*data.length/bars),Math.ceil((i+1)*data.length/bars)));
    const dy = Math.max(.25,(h-4)*size/200);
    ctx.moveTo(x,h/2-dy);
    ctx.lineTo(x,h/2+dy);
  }
  ctx.stroke();
}
function draw() {
  ribbons();
  book.querySelectorAll('canvas').forEach(drawWave);
}
new ResizeObserver(draw).observe(book);
window.addEventListener('resize',draw);
document.addEventListener('site:theme', draw);

// Audio starts only on a direct gesture. Reuse a single element for mobile playback.
const audio = new Audio();
let current = null;
let queue = [];
let animation;
let stopAt = 0;
function row(id) {return book.querySelector('[data-clip="'+id+'"]');}
function updateButtons() {
  const playing = current && !audio.paused;
  for (const el of book.querySelectorAll('[data-clip]')) {
    const active = playing && el.dataset.clip===current;
    const button = el.querySelector('.play-clip');
    el.classList.toggle('playing',!!active);
    button.innerHTML = icon(active?'pause':'play');
    button.setAttribute('aria-label',(active?'Pause ':'Play ')+el.dataset.name);
  }
  const compareButton=extra.querySelector('[data-task="compare"]');
  if(compareButton) {
    compareButton.innerHTML=playing ? icon('pause')+'Stop' : icon('play')+'Before &amp; after';
    compareButton.title=playing ? 'Stop playback' : 'Compare the original and the agent’s take';
  }
  listen.innerHTML = icon(playing?'pause':'play')+'<span>'+(playing?'Stop audio':'Hear both takes')+'</span>';
}
function syncTime() {
  const el=row(current);
  if(!el || audio.paused) return;
  if(stopAt && audio.currentTime>=stopAt) {stop(); return;}
  el.style.setProperty('--position',100*audio.currentTime/clips[current].duration+'%');
  animation=requestAnimationFrame(syncTime);
}
function stop() {
  queue=[];
  audio.pause();
  cancelAnimationFrame(animation);
  updateButtons();
}
function play(id, start=0, end=0) {
  cancelAnimationFrame(animation);
  current=id;
  stopAt=end;
  audio.src=new URL('./audio/'+id+'.wav',import.meta.url).href;
  audio.volume=({heart:1,original:.37,slower:.37,light:.9})[id];
  audio.currentTime=start;
  audio.play().catch(error=>{
    if(error.name==='AbortError') return;
    stop();
    $('#demo-status').textContent='Audio unavailable. Please retry.';
    listen.querySelector('span').textContent='Retry audio';
  });
}
audio.addEventListener('playing',()=>{updateButtons();cancelAnimationFrame(animation);syncTime();});
audio.addEventListener('pause',updateButtons);
audio.addEventListener('ended',()=>queue.length ? play(queue.shift()) : stop());

function take(id,name) {
  const duration=clips[id].duration.toFixed(2)+'s';
  return '<div class="take enter" data-clip="'+id+'" data-name="'+name+'">'+
    '<button type="button" class="play-clip" aria-label="Play '+name+'">'+icon('play')+'</button>'+
    '<span class="name">'+name+'</span>'+
    '<button class="wave" type="button" aria-label="Seek in '+name+'" title="Play from here"><canvas aria-hidden="true"></canvas></button>'+
    '<span class="duration">'+(hidden?'—':duration)+'</span>'+
    '<button class="favorite" type="button" aria-label="'+(hidden?'Choose ':'Star ')+name+'" title="'+(hidden?'Choose and reveal':'Favorite this take')+'" aria-pressed="'+(!hidden && favorites.has(id))+'">'+icon('star')+'</button></div>';
}
function showPair() {
  // Keep the original in place as the agent's variation appears alongside it.
  pair.forEach((id,i)=>{
    const name=hidden?'Take '+('AB'[i]):labels[id];
    const old=lanes.children[i];
    if (old && scene!=='run' && old.dataset.clip===id && old.dataset.name===name) return;
    if (old) old.outerHTML=take(id,name);
    else lanes.insertAdjacentHTML('beforeend',take(id,name));
    if(id==='slower') {
      const label=lanes.children[i].querySelector('.name');
      label.innerHTML=icon('bot')+' Your agent<small>Longer pause</small>';
      label.title='Example revision · a longer pause before “sun”';
    }
  });
}
function action(task,label,symbol) {
  return '<button class="sample-action" type="button" data-task="'+task+'">'+icon(symbol)+label+'</button>';
}
function reveal(winner) {
  hidden=false;
  book.dataset.stage='reveal';
  showPair();
  extra.innerHTML='<div class="insight">'+icon('eye')+(winner?'You picked <strong>'+labels[winner]+'</strong>':'A · '+labels[pair[0]]+' &nbsp; B · '+labels[pair[1]])+action('blind','Shuffle','shuffle')+'</div>';
  draw();
  updateButtons();
}
function showScene(id) {
  stop();
  current=null;
  scene=id;
  elapsed=0;
  book.dataset.stage=id;
  hidden=id==='blind';
  pair=id==='edit' ? ['original','slower'] : firstPair;
  if(hidden && Math.random()<.5) pair=[...firstPair].reverse();
  for(const step of steps) step.setAttribute('aria-pressed',String(step.dataset.scene===id));
  book.style.setProperty('--progress','0');
  showPair();
  const add = $('#add-example');
  add.innerHTML = id==='more' ? icon('x')+'Remove cell' : icon('plus')+'Add cell';
  add.title = id==='more' ? 'Remove the second cell' : 'Insert a sample narration cell';
  if(id==='run') {
    extra.innerHTML='<div class="insight">'+icon('note')+'Note for your agent'+action('note','Add note','plus')+'</div>';
  } else if(id==='more') {
    extra.innerHTML='<div class="mini-line" data-clip="light" data-name="second cell"><span class="cell-no">[02]</span><button class="play-clip" aria-label="Play second cell">'+icon('play')+'</button><p>Some of that light has been traveling for millions of years.</p><button class="remove" title="Remove second cell" aria-label="Remove second cell" data-task="run">'+icon('x')+'</button></div>';
  } else if(id==='note' || id==='edit') {
    const editing=id==='edit';
    const next=editing ? action('compare','Before &amp; after','play') : action('edit',editLabel(),'bot');
    extra.innerHTML='<div class="insight timed"><strong>'+icon('user')+' You</strong>'+
      '<button type="button" data-task="range" title="Play the marked phrase" aria-label="Listen to marked phrase">'+icon('play')+'0.63–1.26s</button>'+
      '<input maxlength="90" aria-label="Edit sample note" placeholder="Add a note…">'+next+'</div>';
    const field=extra.querySelector('input');
    // The static demo only has a recording for the original example prompt.
    field.value=editing ? exampleNote : note;
    if(editing) {
      field.readOnly=true;
      field.setAttribute('aria-label','Example note for this agent take');
    }
    extra.querySelector('.sample-action').title=editing ? 'Compare the original and the agent’s take' : 'Preview the pre-recorded edit for the example note';
  } else {
    extra.innerHTML='<div class="insight">'+icon('shuffle')+'<strong>Which take wins?</strong>'+action('reveal','Reveal','eye')+'</div>';
  }
  draw();
  if(!auto) updateTour();
}

function tick(now) {
  if(!auto || !visible || document.hidden) return;
  if(previous) elapsed+=Math.min(100,now-previous);
  previous=now;
  if(elapsed>=lengths[scene]) showScene(steps[(steps.findIndex(s=>s.dataset.scene===scene)+1)%steps.length].dataset.scene);
  book.style.setProperty('--progress',Math.min(1,elapsed/lengths[scene]));
  timer=requestAnimationFrame(tick);
}
function updateTour() {
  cancelAnimationFrame(timer);
  previous=0;
  book.classList.toggle('touring',auto && visible && !document.hidden);
  tour.innerHTML=icon(auto?'pause':'play');
  tour.title=auto?'Pause tour':'Play tour';
  tour.setAttribute('aria-label',tour.title);
  if(auto && visible && !document.hidden) timer=requestAnimationFrame(tick);
}
function pauseTour() {
  auto=false;
  updateTour();
}
function compare() {
  pauseTour();
  if(!audio.paused) return stop();
  queue=[pair[1]];
  play(pair[0]);
}
listen.addEventListener('click',compare);
book.addEventListener('click',e=>{
  const button=e.target.closest('button');
  if(!button) return;
  if(button===tour){
    stop();
    auto=!auto;
    updateTour();
    return;
  }
  pauseTour();
  const task=button.dataset.task;
  if(button.dataset.scene) return showScene(button.dataset.scene);
  if(button.id==='add-example') return showScene(scene==='more' ? 'run' : 'more');
  if(button.matches('.execute')) return showScene('run');
  if(task==='compare') return compare();
  if(task==='range') {stop();return play('original',.63,1.26);}
  if(task==='reveal') return reveal();
  if(task) return showScene(task);
  const el=button.closest('[data-clip]');
  if(!el) return;
  const id=el.dataset.clip;
  if(button.matches('.favorite')) {
    if(hidden) {favorites.add(id);reveal(id);return;}
    if(favorites.has(id)) favorites.delete(id); else favorites.add(id);
    button.setAttribute('aria-pressed',String(favorites.has(id)));
    return;
  }
  queue=[];
  if(button.matches('.wave')){
    const box=button.getBoundingClientRect();
    const fraction = e.detail ? Math.max(0,Math.min(.999,(e.clientX-box.left)/box.width)) : 0;
    play(id,fraction*clips[id].duration);
  } else if(current===id && !audio.paused) stop();
  else if(current===id && !audio.ended && !stopAt && audio.currentTime>0) audio.play().catch(stop);
  else play(id);
});
book.addEventListener('input',e=>{
  if(!e.target.matches('.timed input') || scene!=='note') return;
  note=e.target.value;
  extra.querySelector('[data-task="edit"]').innerHTML=icon('bot')+editLabel();
});
book.addEventListener('focusin',e=>{ if(e.target.matches('input,:focus-visible') && e.target!==tour) pauseTour(); });
book.addEventListener('pointerdown',e=>{ if(!e.target.closest('#tour-toggle')) pauseTour(); });
motion.addEventListener('change',()=>{if(motion.matches) pauseTour();});
document.addEventListener('visibilitychange',()=>{ if(document.hidden) stop();updateTour(); });
new IntersectionObserver(([entry])=>{
  visible=entry.isIntersecting;
  updateTour();
},{threshold:.15}).observe(book);

showScene('run');
