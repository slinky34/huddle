(() => {
  const root = document.getElementById('draft');
  const lid = root.dataset.league;
  let pos = '', q = '', data = null, busy = false, lastPick = -1, tick = null;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  function toast(msg) {
    const t = document.createElement('div'); t.className = 'toast'; t.textContent = msg;
    document.body.appendChild(t); setTimeout(() => t.remove(), 3000);
  }

  async function load() {
    try {
      const r = await fetch(`/api/league/${lid}/draft?pos=${encodeURIComponent(pos)}&q=${encodeURIComponent(q)}`);
      if (r.status === 401 || r.redirected) return location.reload();
      data = await r.json();
      render();
      if (data.status === 'done' && lastPick !== -1 && lastPick < data.state.total) {
        toast('The draft is complete!'); setTimeout(() => location.href = `/league/${lid}`, 2500);
      }
      lastPick = data.state.made;
    } catch (e) { /* try again next tick */ }
  }

  function render() {
    const d = data, st = d.state, n = d.order.length;
    const myTurn = d.status === 'drafting' && st.on_clock === d.mine;
    const forTeam = $('forTeam') && $('forTeam').checked;
    const canPick = d.status === 'drafting' && !d.paused && (myTurn || (d.is_comm && forTeam));
    // clock
    const clock = $('clock');
    clock.classList.toggle('mine', myTurn);
    if (d.status === 'predraft') {
      clock.innerHTML = `<div><b>The draft hasn't started.</b> <span class="muted">${n} teams, ${d.rounds} rounds, ${d.pick_seconds ? d.pick_seconds + ' seconds a pick' : 'no pick clock'}. This page updates on its own.</span></div>`;
    } else if (d.status === 'done') {
      clock.innerHTML = `<div><b>Draft complete.</b> <a href="/league/${lid}">Go to the league</a></div>`;
    } else {
      const team = d.teams[st.on_clock] || {};
      const secs = d.seconds_left;
      clock.innerHTML = `<div class="big ${secs !== null && secs <= 10 ? 'hurry' : ''}" id="secs">${d.paused ? 'Paused' : (secs === null ? '—' : fmt(secs))}</div>
        <div><div class="muted small">Round ${st.round} · pick ${st.pick_no} of ${st.total}</div>
        <b>${myTurn ? "You're on the clock!" : esc(team.name) + ' is on the clock'}</b>
        ${team.computer || team.autodraft ? '<span class="muted small"> (auto)</span>' : ''}</div>`;
      startTick(secs);
    }
    // available
    $('avail').innerHTML = d.available.map(p => `
      <div class="arow"><span class="rk">${p.rank ?? ''}</span><span class="pos ${p.position}">${p.position}</span>
      <span class="nm"><b>${esc(p.name)}</b><span class="muted small">${esc(p.team || 'FA')}${p.injury ? ' · <span class="inj">' + esc(p.injury) + '</span>' : ''}</span></span>
      <button class="btn small ${canPick ? 'primary' : ''}" data-pick="${p.id}" ${canPick ? '' : 'disabled'}>Draft</button></div>`).join('')
      || '<p class="muted">No players match.</p>';
    // board
    const byPick = {}; d.picks.forEach(p => byPick[p.pick_no] = p);
    let html = d.order.map(tid => `<div class="th ${tid === st.on_clock ? 'clockteam' : ''}" title="${esc(d.teams[tid]?.name)}">${esc(d.teams[tid]?.name)}</div>`).join('');
    for (let r = 0; r < d.rounds; r++) {
      for (let c = 0; c < n; c++) {
        const pickNo = r * n + (r % 2 === 0 ? c : n - 1 - c) + 1;
        const p = byPick[pickNo];
        const now = d.status === 'drafting' && pickNo === st.pick_no;
        html += p ? `<div class="cell ${p.position}"><b>${esc(p.name)}</b><span class="no">${r + 1}.${String(pickNo - r * n).padStart(2, '0')} · ${p.position} ${esc(p.team || '')}</span></div>`
                  : `<div class="cell ${now ? 'now' : ''}"><span class="no">${r + 1}.${String(pickNo - r * n).padStart(2, '0')}</span></div>`;
      }
    }
    const board = $('board');
    board.style.gridTemplateColumns = `repeat(${n}, 118px)`;
    board.innerHTML = html;
    // mine
    const need = {};
    d.slots.forEach(s => need[s] = (need[s] || 0) + 1);
    $('myroster').innerHTML = d.my_roster.length
      ? d.my_roster.map(p => `<div class="mr"><span class="pos ${p.position}">${p.position}</span>${esc(p.name)} <span class="muted small">${esc(p.team || '')}</span></div>`).join('')
      : `<p class="muted small">Lineup: ${d.slots.join(', ')} + ${d.bench} bench.</p>`;
    const auto = $('auto');
    if (auto && d.mine && document.activeElement !== auto) auto.checked = !!d.teams[d.mine]?.autodraft;
  }

  function fmt(s) { return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); }
  function startTick(secs) {
    clearInterval(tick);
    if (secs === null || data.paused) return;
    let left = secs;
    tick = setInterval(() => {
      left = Math.max(0, left - 1);
      const el = $('secs'); if (el) { el.textContent = fmt(left); el.classList.toggle('hurry', left <= 10); }
    }, 1000);
  }

  root.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-pick]');
    if (b && !busy) {
      busy = true; b.disabled = true;
      const r = await fetch(`/api/league/${lid}/draft/pick`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({player_id: b.dataset.pick, for_team: !!($('forTeam') && $('forTeam').checked)})});
      const j = await r.json(); busy = false;
      if (!r.ok) toast(j.error || 'That pick didn\'t go through.'); else toast(`You drafted ${j.player}`);
      load();
    }
    const s = e.target.closest('[data-pos]');
    if (s) { e.preventDefault(); pos = s.dataset.pos; document.querySelectorAll('#posSeg a').forEach(a => a.classList.toggle('on', a === s)); load(); }
  });
  let qt; $('q').addEventListener('input', (e) => { clearTimeout(qt); qt = setTimeout(() => { q = e.target.value; load(); }, 250); });
  const auto = $('auto');
  if (auto) auto.addEventListener('change', async () => {
    await fetch(`/api/league/${lid}/draft/autodraft`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({on: auto.checked})});
    toast(auto.checked ? 'Autodraft is on. Picks are made for you.' : 'Autodraft is off.'); load();
  });
  const ft = $('forTeam'); if (ft) ft.addEventListener('change', render);
  load(); setInterval(load, 2000);
})();
