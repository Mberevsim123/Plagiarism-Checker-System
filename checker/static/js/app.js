/* Plagiarism Checker — progressive enhancement. Every page works without JavaScript. */
(function () {
  'use strict';
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  function syncThemeColor() {
    var t = document.documentElement.getAttribute('data-theme');
    if (!t) return;
    $$('meta[name=theme-color]').forEach(function (m) { m.setAttribute('content', t === 'dark' ? '#0c1522' : '#0f2541'); m.removeAttribute('media'); });
  }
  syncThemeColor();

  /* Theme toggle */
  $$('[data-theme-toggle]').forEach(function (b) {
    b.addEventListener('click', function () {
      var root = document.documentElement;
      var cur = root.getAttribute('data-theme') ||
        (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
      var next = cur === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      try { localStorage.setItem('theme', next); } catch (e) {}
      syncThemeColor();
    });
  });

  /* Mobile sidebar */
  $$('[data-nav-toggle]').forEach(function (b) {
    b.addEventListener('click', function () { document.body.classList.toggle('nav-open'); });
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') document.body.classList.remove('nav-open');
  });
  /* swipe the drawer closed */
  var sb = $('#sidebar'), sx = null;
  if (sb) {
    sb.addEventListener('touchstart', function (e) { sx = e.touches[0].clientX; }, { passive: true });
    sb.addEventListener('touchend', function (e) {
      if (sx !== null && sx - e.changedTouches[0].clientX > 70) document.body.classList.remove('nav-open');
      sx = null;
    });
  }

  /* Dismissible alerts; success/info alerts fade after a while */
  $$('.alert').forEach(function (a) {
    var c = $('.close', a);
    if (c) c.addEventListener('click', function () { a.remove(); });
    if (a.classList.contains('alert-success') || a.classList.contains('alert-info')) {
      setTimeout(function () { a.style.transition = 'opacity .4s'; a.style.opacity = '0'; setTimeout(function () { a.remove(); }, 400); }, 6000);
    }
  });

  /* Confirm destructive actions */
  document.addEventListener('submit', function (e) {
    var f = e.target;
    var msg = f.getAttribute('data-confirm');
    if (msg && !window.confirm(msg)) { e.preventDefault(); return; }
    if (f.hasAttribute('data-loading')) {
      var ov = $('#loading');
      if (ov) {
        ov.classList.add('show');
        var steps = ['Extracting text…', 'Splitting into sentences…', 'Computing semantic embeddings…', 'Comparing against the repository…', 'Building your report…'];
        var i = 0, el = $('.steps', ov);
        if (el) { el.textContent = steps[0]; setInterval(function () { i = Math.min(i + 1, steps.length - 1); el.textContent = steps[i]; }, 1400); }
      }
      $$('button[type=submit], button:not([type])', f).forEach(function (b) { b.disabled = true; });
    }
  }, true);

  /* Show / hide password */
  $$('[data-pw-toggle]').forEach(function (b) {
    b.addEventListener('click', function () {
      var i = b.parentNode.querySelector('input');
      i.type = i.type === 'password' ? 'text' : 'password';
      b.setAttribute('aria-pressed', i.type === 'text');
    });
  });

  /* Print buttons */
  $$('[data-print]').forEach(function (b) { b.addEventListener('click', function () { window.print(); }); });

  /* Back links return to the previous page when it was within the app */
  $$('[data-back]').forEach(function (a) {
    a.addEventListener('click', function (e) {
      if (document.referrer && document.referrer.indexOf(location.origin) === 0 && history.length > 1) { e.preventDefault(); history.back(); }
    });
  });

  /* Auto-submit filter selects */
  $$('[data-autosubmit]').forEach(function (s) { s.addEventListener('change', function () { s.form.submit(); }); });

  /* Upload dropzone */
  $$('.dropzone').forEach(function (dz) {
    var input = $('input[type=file]', dz), info = $('#' + dz.getAttribute('data-info')),
      max = parseInt(dz.getAttribute('data-max-mb') || '10', 10) * 1024 * 1024;
    var allowed = (input.getAttribute('accept') || '').split(',');
    function fmt(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB'; }
    function update() {
      var f = input.files && input.files[0];
      if (!info) return;
      if (!f) { info.classList.remove('show'); return; }
      var ext = '.' + f.name.split('.').pop().toLowerCase(), err = '';
      if (allowed.length && allowed.indexOf(ext) < 0) err = 'Unsupported type — use PDF, DOCX or TXT';
      else if (f.size > max) err = 'Too large — the limit is ' + fmt(max);
      $('.name', info).textContent = f.name;
      $('.size', info).textContent = err || fmt(f.size);
      $('.size', info).style.color = err ? 'var(--crit-text)' : '';
      input.setCustomValidity(err);
      info.classList.add('show');
      var title = document.getElementById('title');
      if (title && !title.value) title.value = f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
    }
    ['dragenter', 'dragover'].forEach(function (ev) { dz.addEventListener(ev, function () { dz.classList.add('drag'); }); });
    ['dragleave', 'drop'].forEach(function (ev) { dz.addEventListener(ev, function () { dz.classList.remove('drag'); }); });
    input.addEventListener('change', update);
    if (info) {
      var clear = $('[data-clear-file]', info);
      if (clear) clear.addEventListener('click', function () { input.value = ''; input.setCustomValidity(''); update(); });
    }
  });

  /* Word / character counter */
  $$('[data-counter]').forEach(function (t) {
    var out = document.getElementById(t.getAttribute('data-counter'));
    function upd() {
      var v = t.value.trim(), w = v ? v.split(/\s+/).length : 0;
      out.textContent = w.toLocaleString() + ' words · ' + t.value.length.toLocaleString() + ' characters';
    }
    t.addEventListener('input', upd); upd();
  });

  /* Check form: require a file or text */
  var cf = $('#check-form');
  if (cf) cf.addEventListener('submit', function (e) {
    var f = $('input[type=file]', cf), t = $('textarea', cf);
    if ((!f.files || !f.files.length) && t.value.trim().length < 30) {
      e.preventDefault(); e.stopImmediatePropagation();
      var err = $('#check-error'); err.hidden = false; t.focus();
      $('#loading').classList.remove('show');
      $$('button', cf).forEach(function (b) { b.disabled = false; });
    }
  });

  /* ---------- report: match inspector ---------- */
  var sents = $$('.sent');
  var insp = $('#inspector');
  if (sents.length && insp) {
    var flagged = sents.filter(function (s) { return !s.classList.contains('orig'); });
    var current = -1;
    var body = $('.ins-body', insp), ph = $('.placeholder', insp);
    var mobile = window.matchMedia('(max-width: 860px)');
    function openSheet() { if (mobile.matches) document.body.classList.add('sheet-open'); }
    function closeSheet() { document.body.classList.remove('sheet-open'); }
    $$('[data-sheet-close]').forEach(function (b) { b.addEventListener('click', closeSheet); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeSheet(); });
    /* swipe down on the handle / header to dismiss */
    var startY = null, head = $('.card-head', insp);
    [$('.sheet-handle', insp), head].forEach(function (h) {
      if (!h) return;
      h.addEventListener('touchstart', function (e) { startY = e.touches[0].clientY; }, { passive: true });
      h.addEventListener('touchmove', function (e) {
        if (startY === null) return;
        var dy = e.touches[0].clientY - startY;
        if (dy > 0) insp.style.transform = 'translateY(' + dy + 'px)';
      }, { passive: true });
      h.addEventListener('touchend', function (e) {
        if (startY === null) return;
        var dy = e.changedTouches[0].clientY - startY;
        insp.style.transform = ''; startY = null;
        if (dy > 80) closeSheet();
      });
    });
    function show(el) {
      sents.forEach(function (s) { s.classList.remove('active'); });
      el.classList.add('active');
      var d = el.dataset, cat = d.cat;
      ph.hidden = true; body.hidden = false;
      $('[data-f=score]', body).textContent = Math.round(parseFloat(d.score) * 100) + '%';
      var badge = $('[data-f=badge]', body);
      badge.className = 'badge ' + (cat === 'Direct match' ? 'badge-crit' : cat === 'Paraphrased match' ? 'badge-warn' : 'badge-good');
      $('.lbl', badge).textContent = cat;
      $('use', badge).setAttribute('href', cat === 'Original' ? '#i-check-circle' : '#i-alert');
      var m = $('[data-f=meter]', body);
      m.className = 'meter ' + (cat === 'Direct match' ? 'crit' : cat === 'Paraphrased match' ? 'warn' : 'good');
      $('i', m).style.width = Math.round(parseFloat(d.score) * 100) + '%';
      $('[data-f=sentence]', body).textContent = el.textContent;
      var hasSrc = !!d.source;
      $('[data-f=srcwrap]', body).hidden = !hasSrc;
      if (hasSrc) {
        $('[data-f=source]', body).textContent = d.source;
        var a = $('[data-f=title]', body);
        a.textContent = d.title || 'Unknown source';
        if (d.href) { a.setAttribute('href', d.href); a.removeAttribute('aria-disabled'); }
        else { a.removeAttribute('href'); a.setAttribute('aria-disabled', 'true'); }
        $('[data-f=origin]', body).textContent = d.origin === 'submission' ? 'Another submission' : 'Repository source';
      }
      $('[data-f=note]', body).textContent = cat === 'Original'
        ? 'Closest match in the corpus is below the paraphrase threshold.'
        : cat === 'Direct match' ? 'Near-identical wording to the source sentence.'
          : 'Same meaning expressed with different wording or structure.';
      var idx = flagged.indexOf(el);
      if (idx >= 0) current = idx;
      $('[data-f=pos]', insp).textContent = flagged.length ? (idx >= 0 ? (idx + 1) : '–') + ' / ' + flagged.length : '0 flagged';
    }
    sents.forEach(function (s) {
      s.addEventListener('click', function () { show(s); openSheet(); });
      s.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); show(s); openSheet(); } });
    });
    function step(dir) {
      if (!flagged.length) return;
      current = (current + dir + flagged.length) % flagged.length;
      var el = flagged[current]; show(el);
      el.scrollIntoView({ behavior: 'smooth', block: mobile.matches ? 'start' : 'center' });
    }
    $$('[data-open-sheet]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (current < 0 && flagged.length) current = 0;
        if (flagged[current]) { show(flagged[current]); flagged[current].scrollIntoView({ behavior: 'smooth', block: 'start' }); }
        openSheet();
      });
    });
    $$('[data-step]', insp).forEach(function (b) { b.addEventListener('click', function () { step(parseInt(b.getAttribute('data-step'), 10)); }); });
    $$('[data-jump]').forEach(function (b) {
      b.addEventListener('click', function (e) {
        var el = sents[parseInt(b.getAttribute('data-jump'), 10)];
        if (!el) return;
        e.preventDefault(); show(el);
        el.scrollIntoView({ behavior: 'smooth', block: mobile.matches ? 'start' : 'center' });
        if (mobile.matches) openSheet();
        else if (window.innerWidth < 1080) insp.scrollIntoView({ behavior: 'smooth' });
      });
    });
    if (flagged.length) show(flagged[0]);
  }

  /* Sentence table filter tabs */
  $$('[data-filter-group]').forEach(function (group) {
    var target = $(group.getAttribute('data-filter-group'));
    $$('[data-filter]', group).forEach(function (b) {
      b.addEventListener('click', function () {
        $$('[data-filter]', group).forEach(function (x) { x.classList.remove('active'); x.setAttribute('aria-selected', 'false'); });
        b.classList.add('active'); b.setAttribute('aria-selected', 'true');
        var f = b.getAttribute('data-filter');
        $$('tbody tr', target).forEach(function (tr) { tr.classList.toggle('filter-hide', f !== 'all' && tr.getAttribute('data-cat') !== f); });
      });
    });
  });

  /* Whole table rows / cards open their record */
  $$('tr[data-href]').forEach(function (tr) {
    tr.addEventListener('click', function (e) {
      if (e.target.closest('a, button, input, select, textarea, label, form')) return;
      if (window.getSelection && String(window.getSelection())) return;
      window.location.href = tr.getAttribute('data-href');
    });
  });

  /* Close the drawer after choosing a destination */
  $$('.sidebar .nav a').forEach(function (a) { a.addEventListener('click', function () { document.body.classList.remove('nav-open'); }); });

  /* Progressive Web App: offline fallback + install prompt */
  if ('serviceWorker' in navigator && window.isSecureContext) {
    window.addEventListener('load', function () { navigator.serviceWorker.register('/sw.js').catch(function () {}); });
  }
  var deferred = null;
  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault(); deferred = e;
    $$('[data-install]').forEach(function (b) { b.hidden = false; });
  });
  $$('[data-install]').forEach(function (b) {
    b.addEventListener('click', function () {
      if (!deferred) return;
      deferred.prompt();
      deferred.userChoice.finally(function () { deferred = null; b.hidden = true; });
    });
  });

  /* Scroll highlighted passage into view on document page */
  var mk = $('mark.hl');
  if (mk) mk.scrollIntoView({ block: 'center' });
})();
