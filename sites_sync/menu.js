(() => {
  const bar = document.getElementById('mirror-nav');
  if (!bar) return;
  const buttons = [...bar.querySelectorAll('button')];
  function close(keepMenu = false) {
    for (const b of buttons) {
      if (!keepMenu || !b.classList.contains('mobile')) b.setAttribute('aria-expanded', 'false');
    }
  }
  for (const b of buttons) {
    b.addEventListener('click', () => {
      const wasOpen = b.getAttribute('aria-expanded') === 'true';
      close(!b.classList.contains('mobile'));
      b.setAttribute('aria-expanded', String(!wasOpen));
    });
  }
  document.addEventListener('click', e => { if (!bar.contains(e.target)) close(); });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      const b = buttons.filter(x => x.getAttribute('aria-expanded') === 'true').pop();
      if (b) { b.setAttribute('aria-expanded','false'); b.focus(); }
    }
  });
  bar.addEventListener('focusout', e => { if (!bar.contains(e.relatedTarget)) close(); });
})();
