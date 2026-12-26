// Production only. Preserve explicit opt-outs from earlier versions.
(() => {
  if (location.origin !== 'https://ffyyytt.github.io' ||
      /^\/website-preview(?:\/|$)/i.test(location.pathname) ||
      window.top !== window.self) return;
  const id = 'G-HEFX4ERE73';
  try {
    if (localStorage.getItem('ffyyytt.analytics') === 'no') return;
  } catch {}
  if (window['ga-disable-' + id]) return;
  window.dataLayer = window.dataLayer || [];
  function gtag() { window.dataLayer.push(arguments); }
  gtag('js', new Date());
  gtag('config', id, {allow_google_signals:false, allow_ad_personalization_signals:false});
  const script = document.createElement('script');
  script.async = true;
  script.src = 'https://www.googletagmanager.com/gtag/js?id=' + id;
  document.head.appendChild(script);
})();
