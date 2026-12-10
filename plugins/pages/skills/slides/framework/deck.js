(function () {
  const slides = Array.from(document.querySelectorAll('.slide'));
  const deck = document.querySelector('.deck');
  let i = 0, on = false;

  slides.forEach((sl, k) => {
    const pg = document.createElement('div');
    pg.className = 'pg';
    pg.textContent = (k + 1) + ' / ' + slides.length;
    sl.appendChild(pg);
    const num = sl.querySelector('.num');
    if (num) num.textContent = (k + 1);
  });

  function fit() {
    const s = Math.min(window.innerWidth / 1280, window.innerHeight / 720);
    document.documentElement.style.setProperty('--present-scale', s);
  }
  function applyZoom() {
    if (on) { deck.style.zoom = '1'; return; }
    const byW = (window.innerWidth - 80) / 1280;
    const byH = (window.innerHeight - 80) / 720;
    deck.style.zoom = Math.max(0.5, Math.min(byW, byH, 1.5));
  }
  // Progressive reveal. In present mode a `.frag` element stays hidden until
  // its step comes up. `data-frag="n"` sets the step; elements sharing a number
  // appear together (a callout and its legend line). Without it, each .frag is
  // its own step in document order. The scrolling view and the PDF export never
  // hide anything: the rule in deck.css only applies under body.present.
  // The press after the last reveal shows the whole slide unfaded. It exists only where a reveal fades
  // something back (.focus or data-dim): elsewhere it changes nothing and reads as a press that did not work.
  function fadesBack(sl) { return !!(sl.closest('.focus') || sl.querySelector('.focus, [data-dim]')); }
  const fragSteps = slides.map(sl => {
    const frags = Array.from(sl.querySelectorAll('.frag'));
    frags.forEach((f, k) => { f._fragKey = f.dataset.frag !== undefined ? parseFloat(f.dataset.frag) : 1e6 + k; });
    const keys = Array.from(new Set(frags.map(f => f._fragKey))).sort((a, b) => a - b);
    frags.forEach(f => { f._fragStep = keys.indexOf(f._fragKey); });
    return { frags, keys, dims: Array.from(sl.querySelectorAll('[data-dim]')), outs: Array.from(sl.querySelectorAll('[data-out]')), total: keys.length ? keys.length + (fadesBack(sl) ? 1 : 0) : 0 };
  });
  let step = 0;
  function applyFrags() { applyFragsAt(i, step); }
  function applyFragsAt(k, step) {
    const fs = fragSteps[k];
    // one press after the last reveal shows the whole slide: nothing faded, data-out parts stay gone
    const whole = fs.keys.length > 0 && step > fs.keys.length;
    fs.frags.forEach(f => {
      f.classList.toggle('frag-on', f._fragStep < step);
      f.classList.toggle('frag-current', !whole && f._fragStep === step - 1);
      f.classList.toggle('frag-past', !whole && f._fragStep < step - 1 && f.dataset.keep === undefined);
    });
    // data-dim="n": a part that fades back once step n (a data-frag value) is shown
    const cur = step > 0 ? fs.keys[Math.min(step, fs.keys.length) - 1] : -Infinity;
    fs.dims.forEach(d => d.classList.toggle('frag-dim', !whole && parseFloat(d.dataset.dim) <= cur));
    // data-out="n": a part that goes away once step n shows
    fs.outs.forEach(d => d.classList.toggle('frag-out', parseFloat(d.dataset.out) <= cur));
  }
  // Reveals in the scrolling view. A slide with reveals gets a Step through control in its foot;
  // pressing it plays that slide's reveals in place, one step per press, as present mode does,
  // while the rest of the page stays as it is. Before the first press and after the last step the
  // slide shows its finished state. The present-mode rules in the page's CSS are copied at load and
  // scoped to the stepping slide (.slide.stepping), so a deck's own reveal rules work here unchanged.
  const STEP_IN = ':is(.slide.stepping, .slide.stepping *)';
  const STEP_OUT = ':not(.slide.stepping, .slide.stepping *)';
  function splitTop(s) {
    const out = []; let d = 0, cur = '';
    for (const ch of s) {
      if (ch === '(' || ch === '[') d++; else if (ch === ')' || ch === ']') d--;
      if (ch === ',' && d === 0) { out.push(cur.trim()); cur = ''; } else cur += ch;
    }
    if (cur.trim()) out.push(cur.trim());
    return out;
  }
  // add to a selector's last compound, before a pseudo-element if it has one
  function onSubject(sel, add) {
    let d = 0;
    for (let k = 0; k < sel.length; k++) {
      const ch = sel[k];
      if (ch === '(' || ch === '[') d++; else if (ch === ')' || ch === ']') d--;
      else if (d === 0 && ch === ':' && (sel[k + 1] === ':' || /^:(before|after|first-line|first-letter)\b/.test(sel.slice(k)))) return sel.slice(0, k) + add + sel.slice(k);
    }
    return sel + add;
  }
  function lastCompound(sel) {
    let d = 0, start = 0;
    for (let k = 0; k < sel.length; k++) {
      const ch = sel[k];
      if (ch === '(' || ch === '[') d++; else if (ch === ')' || ch === ']') d--;
      else if (d === 0 && /[\s>+~]/.test(ch)) start = k + 1;
    }
    return sel.slice(start);
  }
  // "body.present X" gets a copy, "body:not(.present) X" limited to the stepping slide; the harness's
  // own rules (the slide box, the deck, the bars) get none. "body:not(.present) X", the finished
  // state of the scrolling view, stops applying inside the stepping slide.
  function steppingSelector(text) {
    const add = [], keep = [];
    let changed = false;
    for (const part of splitTop(text)) {
      if (part.startsWith('body.present ')) {
        const rest = part.slice('body.present '.length).trim();
        if (!/^\.(deck|present-bar|present-btn|floatnav|step-ctl|sr-rail)\b/.test(rest) && !/\.slide\b/.test(lastCompound(rest)))
          add.push('body:not(.present) ' + onSubject(rest, STEP_IN));
        keep.push(part);
      } else if (part.startsWith('body:not(.present) ')) {
        keep.push(onSubject(part, STEP_OUT)); changed = true;
      } else keep.push(part);
    }
    return { add: add.join(', '), keep: changed ? keep.join(', ') : null };
  }
  function scopeRevealRules() {
    const extra = [];
    const walk = (rules, wrap) => {
      for (const r of Array.from(rules)) {
        if (r.selectorText !== undefined && r.style) {
          const s = steppingSelector(r.selectorText);
          if (s.keep) r.selectorText = s.keep;
          if (s.add) extra.push(wrap(s.add + '{' + r.style.cssText + '}'));
        } else if (r.cssRules && r.conditionText !== undefined) {
          const at = (typeof CSSMediaRule !== 'undefined' && r instanceof CSSMediaRule) ? '@media ' : '@supports ';
          walk(r.cssRules, t => wrap(at + r.conditionText + '{' + t + '}'));
        }
      }
    };
    for (const sh of Array.from(document.styleSheets)) {
      let rules; try { rules = sh.cssRules; } catch (e) { continue; }
      walk(rules, t => t);
    }
    if (!extra.length) return;
    const st = document.createElement('style');
    st.dataset.deck = 'stepping';
    // screen only: a printed or exported deck always shows every slide finished
    st.textContent = '@media screen{\n' + extra.join('\n') + '\n}';
    document.head.appendChild(st);
  }
  let stepping = -1, sstep = 0;
  function paintCtl(k) {
    const c = slides[k].querySelector(':scope > .step-ctl');
    if (!c) return;
    const live = stepping === k;
    c.classList.toggle('on', live);
    c.querySelector('.sc-n').textContent = live ? 'Step ' + sstep + ' of ' + fragSteps[k].total : '';
  }
  function startStepping(k) {
    endStepping();
    stepping = k; sstep = 0;
    slides[k].classList.add('stepping');
    applyFragsAt(k, 0);
    paintCtl(k);
  }
  function endStepping() {
    if (stepping < 0) return;
    const k = stepping;
    stepping = -1;
    slides[k].classList.remove('stepping');
    paintCtl(k);
  }
  function stepInPlace(d) {
    if (stepping < 0) return;
    sstep = Math.max(0, sstep + d);
    // past the last step the slide is whole again, as before the first press
    if (sstep > fragSteps[stepping].total) { endStepping(); return; }
    applyFragsAt(stepping, sstep);
    paintCtl(stepping);
  }
  slides.forEach((sl, k) => {
    if (!fragSteps[k].total) return;
    const c = document.createElement('div');
    c.className = 'step-ctl';
    c.innerHTML = '<button type="button" class="sc-play" title="Show this slide one reveal at a time. → or Space steps, Esc shows the whole slide.">▶ Step through</button>' +
      '<button type="button" class="sc-prev" aria-label="Previous step">‹</button><span class="sc-n" aria-live="polite"></span>' +
      '<button type="button" class="sc-next" aria-label="Next step">›</button>' +
      '<button type="button" class="sc-stop" aria-label="Show the whole slide" title="Show the whole slide (Esc)">✕</button>';
    c.addEventListener('click', e => {
      e.stopPropagation();
      const b = e.target.closest('button'); if (!b) return;
      if (b.classList.contains('sc-play')) startStepping(k);
      else if (b.classList.contains('sc-next')) stepInPlace(1);
      else if (b.classList.contains('sc-prev')) stepInPlace(-1);
      else endStepping();
    });
    sl.appendChild(c);
  });
  scopeRevealRules();

  // Reveal on scroll: the switch beside Present, on unless turned off in this browser. A slide with
  // reveals stays pinned in the middle of the window while the reader scrolls through its reveals,
  // one step per stretch of scroll, and moves on after the last one. It is ordinary page scrolling
  // made longer (a taller box around the slide, the slide sticky inside it), so the wheel, the
  // trackpad, the scrollbar and the keys all drive it, and nothing moves unless the reader scrolls.
  const SR_KEY = 'deck.revealOnScroll';
  let srOn = false, srWas = false, srQueued = false;
  const pins = [];
  function srStepPx() { return Math.max(220, window.innerHeight * 0.35); }
  function srTopV(sl) { return Math.max(0, (window.innerHeight - sl.getBoundingClientRect().height) / 2); }
  function srLayout() {
    const z = parseFloat(deck.style.zoom) || 1, stepV = srStepPx();
    pins.forEach(p => {
      const sl = slides[p.k], h = sl.offsetHeight;
      p.wrap.style.height = (h + (fragSteps[p.k].total + 1) * stepV / z) + 'px';
      sl.style.top = Math.max(0, (window.innerHeight / z - h) / 2) + 'px';
      srBuild(p);
    });
    srTick();
  }
  // The reveals follow the scroll continuously. Each step's change is recorded once as a paused
  // animation (srBuild), and the scroll position seeks it, so a reveal is half shown when the reader
  // has scrolled half of its stretch. Neighbouring steps overlap by SR_OVERLAP of a step, so the next
  // reveal starts while the previous one is still coming in.
  const SR_OVERLAP = 1;
  const SR_PROPS = ['opacity', 'visibility', 'transform', 'translate', 'scale', 'rotate', 'filter', 'clip-path',
    'color', 'background-color', 'border-top-color', 'border-right-color', 'border-bottom-color', 'border-left-color',
    'box-shadow', 'fill', 'stroke', 'stroke-dashoffset', 'fill-opacity', 'stroke-opacity'];
  const srCamel = q => q.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
  function srSecs(list) { return list.split(',').map(v => parseFloat(v) * (/ms\s*$/.test(v) ? 0.001 : 1) || 0); }
  function srUnbuild(p) { (p.anims || []).forEach(a => a.cancel()); p.anims = []; }
  // the part of the slide's stretch that step k → k+1 plays in, as fractions of the whole stretch
  function srWindow(N, k) { const len = (1 + SR_OVERLAP) / (N + SR_OVERLAP), a = k / (N + SR_OVERLAP); return [a, a + len]; }
  function srBuild(p) {
    srUnbuild(p);
    const sl = slides[p.k], N = fragSteps[p.k].total;
    const els = [sl, ...sl.querySelectorAll('*')].filter(e => !e.closest('.step-ctl'));
    const vals = [], tim = [];
    for (let s = 0; s <= N; s++) {
      sl.classList.add('scrubbing');
      applyFragsAt(p.k, s);
      // a deck rule can out-rank .scrubbing with its own !important transition: end any that started
      sl.getAnimations({ subtree: true }).forEach(a => { if (a.transitionProperty) a.finish(); });
      vals.push(els.map(e => { const cs = getComputedStyle(e); return SR_PROPS.map(q => cs.getPropertyValue(q)); }));
      sl.classList.remove('scrubbing');
      // the deck's own transition timing for reaching state s keeps its staggers inside the step
      tim.push(els.map(e => {
        const cs = getComputedStyle(e), d = srSecs(cs.transitionDelay), du = srSecs(cs.transitionDuration);
        let a = Infinity, b = 0;
        du.forEach((x, j) => { const y = d[j % d.length] || 0; if (x > 0) { a = Math.min(a, y); b = Math.max(b, y + x); } });
        return b > 0 ? [Math.max(0, a), b] : null;
      }));
    }
    sl.classList.add('scrubbing');
    const same = (u, v, qs) => qs.every(q => u[q] === v[q]);
    const span = [];
    for (let k = 0; k < N; k++) {
      let T = 0;
      els.forEach((e, j) => { const t = tim[k + 1][j]; if (t && !same(vals[k][j], vals[k + 1][j], SR_PROPS.map((_, q) => q))) T = Math.max(T, t[1]); });
      span.push(T);
    }
    els.forEach((e, j) => {
      const qs = SR_PROPS.map((_, q) => q).filter(q => vals.some(v => v[j][q] !== vals[0][j][q]));
      if (!qs.length) return;
      const frame = (s, offset, easing) => {
        const f = { offset }; if (easing) f.easing = easing;
        qs.forEach(q => { f[srCamel(SR_PROPS[q])] = vals[s][j][q]; });
        return f;
      };
      const kf = [frame(0, 0)];
      let last = 0;
      for (let k = 0; k < N; k++) {
        if (same(vals[k][j], vals[k + 1][j], qs)) continue;
        const [w0, w1] = srWindow(N, k), t = tim[k + 1][j], T = span[k];
        let a = t && T ? w0 + (w1 - w0) * t[0] / T : w0, b = t && T ? w0 + (w1 - w0) * t[1] / T : w1;
        a = Math.max(a, last); b = Math.min(1, Math.max(b, a + 0.001));
        kf.push(frame(k, a, 'ease-in-out'), frame(k + 1, b));
        last = b;
      }
      kf.push(frame(N, 1));
      const an = e.animate(kf, { duration: 1000, fill: 'both' });
      an.pause();
      p.anims.push(an);
    });
    p.t = -1; p.step = -1;
    // the progress rail: one line beside the slide that fills as the reader scrolls through it
    if (!p.rail) {
      p.rail = document.createElement('div');
      p.rail.className = 'sr-rail';
      p.rail.setAttribute('aria-hidden', 'true');
      p.rail.innerHTML = '<i></i><b></b><em></em>';
      // a sticky box with the slide's size and top, taking no room: the browser moves it with the
      // slide in the same frame, so the rail inside it never lags behind the scroll
      p.railBox = document.createElement('div');
      p.railBox.className = 'sr-railbox';
      p.railBox.appendChild(p.rail);
      sl.after(p.railBox);
    }
    srPlaceRail(p);
  }
  // the rail sits level with the slide, which moves inside its wrap while it is pinned:
  // edge = on the slide's right edge, full height; right and left = in the margin beside the slide
  function srPlaceRail(p) {
    if (!p.rail) return;
    const sl = slides[p.k], place = document.body.dataset.railPlace || 'right';
    const x = sl.offsetLeft, w = sl.offsetWidth, h = sl.offsetHeight;
    const len = place === 'edge' ? h : Math.round(h * 0.6);
    const b = p.railBox.style;
    b.top = sl.style.top; b.height = h + 'px'; b.marginTop = -h + 'px';
    p.rail.style.height = len + 'px';
    p.rail.style.left = (place === 'edge' ? x + w - 3 : place === 'left' ? x - 16 : x + w + 14) + 'px';
    p.rail.style.top = (h - len) / 2 + 'px';
  }
  function srTick() {
    const stepV = srStepPx();
    pins.forEach(p => {
      const sl = slides[p.k], N = fragSteps[p.k].total, scrolled = srTopV(sl) - p.wrap.getBoundingClientRect().top;
      // the first two pixels count as the start, so a slide reached by a jump shows its step 0 exactly
      const t = scrolled < 2 ? 0 : Math.min(1, scrolled / (N * stepV));
      if (p.t === t) return;
      p.t = t;
      p.anims.forEach(a => { a.currentTime = t * 1000; });
      if (p.rail) {
        p.rail.style.setProperty('--t', t.toFixed(4));
        p.rail.classList.toggle('live', t > 0 && t < 1);
      }
      // a step counts as shown once its reveal has fully come in
      let s = 0; while (s < N && srWindow(N, s)[1] <= t + 1e-6) s++;
      if (p.step === s) return;
      p.step = s;
      const c = sl.querySelector(':scope > .step-ctl');
      if (c) c.querySelector('.sc-n').textContent = 'Step ' + s + ' of ' + N + (s < N ? ' · scroll ↓' : '');
    });
  }
  function srOnScroll() {
    if (srQueued) return;
    srQueued = true;
    requestAnimationFrame(() => { srQueued = false; srTick(); });
  }
  function srEnable() {
    if (srOn) return;
    srOn = true;
    endStepping();
    document.body.classList.add('reveal-scroll');
    slides.forEach((sl, k) => {
      if (!fragSteps[k].total) return;
      const wrap = document.createElement('div');
      wrap.className = 'pin-wrap';
      sl.parentNode.insertBefore(wrap, sl);
      wrap.appendChild(sl);
      sl.classList.add('stepping', 'pinned');
      pins.push({ k, wrap, step: -1 });
    });
    window.addEventListener('scroll', srOnScroll, { passive: true });
    srLayout();
  }
  function srDisable() {
    if (!srOn) return;
    srOn = false;
    document.body.classList.remove('reveal-scroll');
    window.removeEventListener('scroll', srOnScroll);
    pins.splice(0).forEach(p => {
      const sl = slides[p.k];
      srUnbuild(p);
      if (p.rail) p.rail.remove();
      sl.classList.remove('stepping', 'pinned', 'scrubbing');
      sl.style.top = '';
      p.wrap.replaceWith(sl);
    });
  }
  // bring slide k to the middle of the window; a pinned slide lands on its first step
  function srScrollTo(k, smooth) {
    const sl = slides[k], p = pins.find(q => q.k === k), r = sl.getBoundingClientRect();
    const top = p ? window.scrollY + p.wrap.getBoundingClientRect().top - srTopV(sl) + 1
                  : window.scrollY + r.top + r.height / 2 - window.innerHeight / 2;
    // a jump of more than three windows is instant: a smooth one would play every pinned slide on the way
    const behavior = smooth && Math.abs(top - window.scrollY) < 3 * window.innerHeight ? 'smooth' : 'auto';
    window.scrollTo({ top: Math.max(0, top), behavior });
  }
  // the arrow keys stop at every step of a pinned slide and at the middle of every other slide
  function srMove(d) {
    const y = window.scrollY, stepV = srStepPx(), H = window.innerHeight, stops = [];
    slides.forEach((sl, k) => {
      const p = pins.find(q => q.k === k);
      if (p) {
        const base = y + p.wrap.getBoundingClientRect().top - srTopV(sl);
        const N = fragSteps[k].total;
        stops.push(base + 1);
        for (let s = 0; s < N; s++) stops.push(base + srWindow(N, s)[1] * N * stepV + 1);
      } else {
        const r = sl.getBoundingClientRect();
        stops.push(y + r.top + r.height / 2 - H / 2);
      }
    });
    const t = d > 0 ? stops.find(v => v > y + 2) : stops.slice().reverse().find(v => v < y - 2);
    if (t !== undefined) window.scrollTo({ top: Math.max(0, t), behavior: 'smooth' });
  }
  window.addEventListener('resize', () => { if (srOn) srLayout(); });
  window.addEventListener('beforeprint', () => { if (srOn) { srWas = true; srDisable(); } });
  window.addEventListener('afterprint', () => { if (srWas && !on) { srWas = false; srEnable(); } });
  function show(n, revealAll) {
    i = Math.max(0, Math.min(slides.length - 1, n));
    slides.forEach((sl, k) => sl.classList.toggle('current', k === i));
    step = revealAll ? fragSteps[i].total : 0;
    applyFrags();
  }
  function advance() {
    if (step < fragSteps[i].total) { step++; applyFrags(); return; }
    if (i < slides.length - 1) show(i + 1);
  }
  function retreat() {
    if (step > 0) { step--; applyFrags(); return; }
    if (i > 0) show(i - 1, true);
  }
  // Previous/next slide outside present mode: there is no single "current"
  // slide in the normal scrolling view, so step from whichever slide is
  // nearest the viewport centre and scroll smoothly to the next one.
  function stepSlide(delta) {
    if (on) { delta > 0 ? advance() : retreat(); return; }
    if (srOn) { srMove(delta); return; }
    const next = Math.max(0, Math.min(slides.length - 1, nearestToViewportCenter() + delta));
    slides[next].scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  function nearestToViewportCenter() {
    const mid = window.innerHeight / 2;
    let best = 0, bestD = Infinity;
    slides.forEach((sl, k) => {
      const r = sl.getBoundingClientRect();
      const d = Math.abs(r.top + r.height / 2 - mid);
      if (d < bestD) { bestD = d; best = k; }
    });
    return best;
  }
  // full=false fills the browser window only (the Window button, W): reveals
  // and keys work the same, but macOS never switches to a full-screen Space.
  function enter(at, full = true) {
    // the slide in the middle is read before the pinned slides let go, which moves the page
    const start = at === undefined ? nearestToViewportCenter() : at;
    endStepping();
    srWas = srOn;
    srDisable();
    on = true;
    document.body.classList.add('present');
    deck.style.zoom = '1';
    fit();
    show(start);
    const el = document.documentElement;
    if (full && el.requestFullscreen) el.requestFullscreen().catch(() => {});
  }
  function exit() {
    on = false;
    document.body.classList.remove('present');
    slides.forEach(sl => sl.classList.remove('current'));
    applyZoom();
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    if (srWas) { srWas = false; srEnable(); }
    slides[i] && srScrollTo(i, false);
  }

  window.addEventListener('keydown', (e) => {
    // A key held with Cmd, Ctrl or Alt is the browser's own: find in page, back and forward.
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'f' || e.key === 'F') {
      const f = e.target;
      if (f && (f.tagName === 'INPUT' || f.tagName === 'TEXTAREA' || f.isContentEditable)) return;
      e.preventDefault();
      // Present mode without fullscreen (opened at #present) goes fullscreen
      // first; only a second F leaves.
      if (on && !document.fullscreenElement && document.documentElement.requestFullscreen) {
        document.documentElement.requestFullscreen().catch(() => exit());
      } else { on ? exit() : enter(); }
      return;
    }
    if ((e.key === 'w' || e.key === 'W') && !e.metaKey && !e.ctrlKey) {
      const t = e.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      e.preventDefault();
      on ? exit() : enter(undefined, false);
      return;
    }
    // While a slide steps in the scrolling view, → / Space / Page Down step it, ← / Page Up step back,
    // Esc shows the whole slide again.
    if (!on && stepping >= 0) {
      const tt = e.target;
      if (!(tt && (tt.tagName === 'INPUT' || tt.tagName === 'TEXTAREA' || tt.isContentEditable))) {
        if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') { e.preventDefault(); stepInPlace(1); return; }
        if (e.key === 'ArrowLeft' || e.key === 'PageUp') { e.preventDefault(); stepInPlace(-1); return; }
        if (e.key === 'Escape') { e.preventDefault(); endStepping(); return; }
      }
    }
    // All four arrows move to the previous/next slide everywhere, not just in
    // full-screen present mode — outside it, stepSlide() scrolls instead of
    // switching a "current" slide. Skipped while typing (e.g. a comment box)
    // so the deck doesn't steal the keystroke from a text field. Up/Down also
    // give up the browser's native small-scroll nudge on the plain page —
    // deliberate: mouse wheel, trackpad and Page Up/Down are unaffected, and
    // every arrow meaning the same thing matches how Keynote/PowerPoint/
    // reveal.js already behave.
    const t = e.target;
    const typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    if (!typing && (e.key === 'ArrowRight' || e.key === 'ArrowDown' ||
                     e.key === 'ArrowLeft' || e.key === 'ArrowUp')) {
      e.preventDefault();
      stepSlide((e.key === 'ArrowRight' || e.key === 'ArrowDown') ? 1 : -1);
      return;
    }
    if (!on) return;
    if (e.key === 'PageDown' || e.key === ' ') { e.preventDefault(); advance(); }
    else if (e.key === 'PageUp') { e.preventDefault(); retreat(); }
    else if (e.key === 'Home') { e.preventDefault(); show(0); }
    else if (e.key === 'End') { e.preventDefault(); show(slides.length - 1); }
    else if (e.key === 'Escape') { exit(); }
  });
  window.addEventListener('resize', () => { on ? fit() : applyZoom(); });
  applyZoom();
  document.addEventListener('fullscreenchange', () => {
    if (!document.fullscreenElement && on) exit();
  });

  // Components (references/components.md). .stamp[data-word][data-date] is drawn here as an SVG seal;
  // .copycmd copies its data-copy (else its <code>) when clicked and says "copied" for a moment; a
  // .tabbar link to #id moves to that slide, in present mode too. None of it moves the slide on.
  document.querySelectorAll('.stamp[data-word]').forEach((el, n) => {
    const id = 'stamp-arc-' + n;
    const pts = [], teeth = 36;
    for (let k = 0; k < teeth * 2; k++) {
      const a = Math.PI * k / teeth, r = k % 2 ? 91 : 98;
      pts.push((100 + r * Math.cos(a)).toFixed(1) + ',' + (100 + r * Math.sin(a)).toFixed(1));
    }
    const word = el.dataset.word, date = el.dataset.date || '';
    el.setAttribute('role', 'img');
    if (!el.hasAttribute('aria-label')) el.setAttribute('aria-label', (word + ' ' + date).trim());
    el.innerHTML = '<svg viewBox="0 0 200 200" aria-hidden="true"><defs>' +
      '<linearGradient id="' + id + '-g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" style="stop-color:var(--accent)"/><stop offset="1" style="stop-color:var(--wrong)"/></linearGradient>' +
      '<path id="' + id + '" d="M28,100 A72,72 0 0 0 172,100"/></defs>' +
      '<polygon class="edge" points="' + pts.join(' ') + '" style="stroke:url(#' + id + '-g)" stroke-width="2.5"/>' +
      '<circle class="ring" cx="100" cy="100" r="74" style="stroke:url(#' + id + '-g)"/>' +
      '<circle class="ring2" cx="100" cy="100" r="50" style="stroke:url(#' + id + '-g)"/>' +
      '<text class="word" x="100" y="108"></text>' +
      (date ? '<text class="date"><textPath href="#' + id + '" startOffset="50%" text-anchor="middle"></textPath></text>' : '') + '</svg>';
    const wd = el.querySelector('.word'); wd.textContent = word;
    wd.style.fontSize = (word.length > 6 ? 17 : word.length > 4 ? 21 : 25) + 'px';
    const tp = el.querySelector('textPath'); if (tp) tp.textContent = date;
  });
  document.querySelectorAll('.copycmd').forEach(b => b.addEventListener('click', e => {
    e.stopPropagation();
    const code = b.querySelector('code'), txt = b.dataset.copy != null ? b.dataset.copy : (code ? code.textContent : '');
    const lab = b.querySelector(':scope > span:last-child') || b;
    const done = () => { lab.dataset.was = lab.dataset.was || lab.textContent; lab.textContent = 'copied'; setTimeout(() => { lab.textContent = lab.dataset.was; }, 1400); };
    const legacy = () => { const t = document.createElement('textarea'); t.value = txt; t.style.cssText = 'position:fixed;opacity:0'; document.body.appendChild(t); t.select();
      try { if (document.execCommand('copy')) done(); } catch (err) {} t.remove(); };
    if (navigator.clipboard) navigator.clipboard.writeText(txt).then(done, legacy); else legacy();
  }));
  document.querySelectorAll('.tabbar a.tab[href^="#"]').forEach(a => a.addEventListener('click', e => {
    const t = document.getElementById(a.getAttribute('href').slice(1));
    if (t) { e.preventDefault(); e.stopPropagation(); window.deckGo(t); }
  }));

  // window.deckGo(el): jump to the slide holding el (a slide, or anything inside one),
  // at its first step when presenting, scrolled to it otherwise. Deck-local navigation
  // (a menu of links between slides) calls it.
  window.deckGo = (el) => {
    const sl = el && (el.closest ? el.closest('.slide') : null);
    const k = slides.indexOf(sl);
    if (k < 0) return;
    if (on) show(k); else srScrollTo(k, true);
  };

  const bar = document.createElement('div');
  bar.className = 'present-bar';
  const win = document.createElement('button');
  win.className = 'present-btn present-win';
  win.textContent = '▢ Window';
  win.title = 'Present in this window, not full screen (W). ←/→ or Space to move, Esc to exit.';
  win.onclick = () => enter(undefined, false);
  const btn = document.createElement('button');
  btn.className = 'present-btn';
  btn.textContent = '▶ Present';
  btn.title = 'Full-screen present (F). ←/→ or Space to move (one reveal at a time), Esc to exit.';
  btn.onclick = () => enter();
  const sw = document.createElement('button');
  sw.type = 'button';
  sw.className = 'present-btn reveal-switch';
  function paintSwitch() {
    sw.textContent = (srOn ? '◉' : '○') + ' Reveal on scroll';
    sw.setAttribute('aria-pressed', String(srOn));
    sw.title = srOn ? 'On: a slide with reveals stays in place while you scroll through them. Press to turn it off.'
                    : 'Off: every slide shows its finished state while you scroll. Press to turn it on.';
  }
  sw.onclick = () => {
    const k = nearestToViewportCenter();
    srOn ? srDisable() : srEnable();
    try { localStorage.setItem(SR_KEY, srOn ? '1' : '0'); } catch (e) {}
    paintSwitch();
    srScrollTo(k, false);
  };
  bar.append(sw, win, btn);
  document.body.appendChild(bar);

  let srPref = null;
  try { srPref = localStorage.getItem(SR_KEY); } catch (e) {}
  if (srPref !== '0') srEnable();
  paintSwitch();

  // Opened as deck.html#present or #present-4: straight into present mode at
  // that slide. Fullscreen needs a user gesture, so it is refused here and the
  // presentation fills the window instead; F or the browser's own fullscreen
  // key takes it the rest of the way.
  const start = location.hash.match(/^#present(?:-(\d+))?$/);
  if (start) enter(Math.max(0, Math.min(slides.length - 1, (Number(start[1]) || 1) - 1)));
})();
