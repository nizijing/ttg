/* 战斗回放播放器：读取服务端注入的 JSON 日志，逐步播放回合动画 */
(function () {
  'use strict';

  var logEl = document.getElementById('battle-log');
  if (!logEl) return;

  var LOG = JSON.parse(logEl.textContent || '[]');
  var TOTAL = LOG.length;
  var roundLabel = document.getElementById('round-label');
  var playArea = document.getElementById('play-area');
  var btnPlay = document.getElementById('btn-play');
  var btnPause = document.getElementById('btn-pause');
  var btnRestart = document.getElementById('btn-restart');

  var SLEEP_BASE = 550;      // 事件间隔（毫秒）
  var SLEEP_EFFECT = 480;    // 每个效果的间隔

  var cancelled = false;     // 中断标志（暂停/重播）
  var playing = false;
  var pos = { round: 0, event: 0 };  // 断点续播位置

  function el(id) {
    return document.querySelector('.combatant[data-id="' + id + '"]');
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function resetAll() {
    // 全员回到满血状态
    document.querySelectorAll('.combatant').forEach(function (c) {
      var max = parseInt(c.getAttribute('data-max'), 10) || 100;
      setHp(c, max);
      c.classList.remove('acting', 'hit', 'healed', 'downed');
    });
    playArea.innerHTML = '<div class="text-muted text-center">战斗开始！</div>';
    roundLabel.textContent = '第 0 / ' + TOTAL + ' 回合';
  }

  function setHp(c, hp) {
    var max = parseInt(c.getAttribute('data-max'), 10) || 100;
    var pct = Math.max(0, Math.min(100, (hp / max) * 100));
    var fill = c.querySelector('.hp-fill');
    var text = c.querySelector('.hp-text');
    if (fill) fill.style.width = pct + '%';
    if (text) text.textContent = hp + '/' + max;
    c.classList.toggle('downed', hp <= 0);
  }

  function appendLine(html) {
    var div = document.createElement('div');
    div.className = 'play-line small mb-1';
    div.innerHTML = html;
    playArea.appendChild(div);
    playArea.scrollTop = playArea.scrollHeight;
    requestAnimationFrame(function () { div.classList.add('show'); });
  }

  function effectHtml(ev, eff, nameMap) {
    var targetName = nameMap[eff.target] || eff.target;
    var tags = (eff.crit ? '❗暴击 ' : '') + (eff.combo ? '⚡连击 ' : '');
    if (eff.type === 'damage') {
      return '<span class="text-danger">💥 ' + targetName + ' 受到 ' + eff.value + ' 伤害' +
        (tags ? '（' + tags.trim() + '）' : '') +
        (eff.down ? '，倒地！' : '') + '</span>';
    }
    if (eff.type === 'heal') {
      return '<span class="text-success">💚 ' + targetName + ' 回复 ' + eff.value + ' 血量' +
        (eff.crit ? '（❗暴击）' : '') + '</span>';
    }
    if (eff.type === 'revive') {
      return '<span class="text-warning">✨ ' + targetName + ' 复活！回复 ' + eff.value + ' 血量' +
        (eff.crit ? '（❗暴击）' : '') + '</span>';
    }
    return targetName;
  }

  // 预处理：建立角色 id -> 名字 映射（来自日志中出现的 actor/target）
  function buildNameMap() {
    var map = {};
    LOG.forEach(function (r) {
      r.events.forEach(function (ev) {
        if (ev.actor) map[ev.actor] = map[ev.actor] || ev.actor;
        ev.effects.forEach(function (eff) {
          map[eff.target] = map[eff.target] || eff.target;
        });
      });
    });
    // 用页面上的真实名字覆盖
    document.querySelectorAll('.combatant').forEach(function (c) {
      var nameEl = c.querySelector('.fw-bold');
      map[c.getAttribute('data-id')] = nameEl ? nameEl.textContent : c.getAttribute('data-id');
    });
    return map;
  }

  async function processEvent(ev, nameMap) {
    var actorEl = el(ev.actor);
    if (actorEl) {
      actorEl.classList.add('acting');
    }
    if (ev.action) {
      var who = actorEl && actorEl.querySelector('.fw-bold')
        ? actorEl.querySelector('.fw-bold').textContent : (nameMap[ev.actor] || ev.actor);
      appendLine('<strong>' + who + '</strong> ' + ev.action);
    }
    await sleep(SLEEP_BASE);

    for (var i = 0; i < ev.effects.length; i++) {
      if (cancelled) return false;
      var eff = ev.effects[i];
      var targetEl = el(eff.target);
      if (targetEl) {
        setHp(targetEl, eff.hp);
        targetEl.classList.remove('hit', 'healed');
        if (eff.type === 'damage') {
          targetEl.classList.add('hit');
        } else {
          targetEl.classList.add('healed');
        }
      }
      appendLine(effectHtml(ev, eff, nameMap));
      await sleep(SLEEP_EFFECT);
    }
    if (actorEl) {
      actorEl.classList.remove('acting');
    }
    return !cancelled;
  }

  async function playRound(roundIdx, startEvent, nameMap) {
    var data = LOG[roundIdx];
    roundLabel.textContent = '第 ' + (roundIdx + 1) + ' / ' + TOTAL + ' 回合';
    appendLine('<span class="round-badge">⚔ 第 ' + (roundIdx + 1) + ' 回合</span>');
    await sleep(400);
    for (var i = startEvent; i < data.events.length; i++) {
      if (cancelled) return { round: roundIdx, event: i };
      var ok = await processEvent(data.events[i], nameMap);
      if (!ok) return { round: roundIdx, event: i + 1 };
    }
    return null; // 本回合完成
  }

  async function playLoop(from) {
    var nameMap = buildNameMap();
    var state = from;
    for (var r = state.round; r < TOTAL; r++) {
      if (cancelled) return;
      var next = await playRound(r, r === state.round ? state.event : 0, nameMap);
      if (next) { pos = next; return; }
    }
    // 全部播完
    appendLine('<div class="text-success fw-bold mt-1">—— 战斗结束 ——</div>');
    setPlaying(false);
    pos = { round: 0, event: 0 };
  }

  function setPlaying(v) {
    playing = v;
    btnPlay.disabled = v;
    btnPause.disabled = !v;
    btnRestart.disabled = v;
  }

  function start() {
    cancelled = true;
    // 等当前协程退出后再开新协程
    setTimeout(function () {
      cancelled = false;
      resetAll();
      pos = { round: 0, event: 0 };
      setPlaying(true);
      playLoop({ round: 0, event: 0 });
    }, 30);
  }

  function pause() {
    cancelled = true;
    setPlaying(false);
  }

  function resume() {
    if (playing) return;
    if (pos.round >= TOTAL) { start(); return; }
    cancelled = false;
    setPlaying(true);
    playLoop({ round: pos.round, event: pos.event });
  }

  btnPlay.addEventListener('click', function () {
    if (pos.round >= TOTAL) { start(); } else { resume(); }
  });
  btnPause.addEventListener('click', pause);
  btnRestart.addEventListener('click', start);

  // 初始状态
  resetAll();
})();
