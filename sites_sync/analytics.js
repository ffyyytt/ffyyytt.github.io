// Only the deployed GitHub Pages hostname can send analytics.
(() => {
  if (location.pathname.startsWith('/website-preview/') || location.origin !== 'https://ffyyytt.github.io' || window.top !== window.self) return;
  const id = 'G-HEFX4ERE73';
  const key = 'ffyyytt.analytics';
  let enabled = false;
  try { enabled = localStorage.getItem(key) === 'yes'; } catch {}
  const button = document.createElement('button');
  button.type = 'button';
  button.style.cssText = 'display:block;margin:16px auto;padding:8px 14px;border:1px solid #ccc;border-radius:6px;background:white;color:#444;font:14px Arial;cursor:pointer';
  function update() {
    button.textContent = enabled ? 'Disable Google Analytics' : 'Allow Google Analytics';
    button.setAttribute('aria-pressed',String(enabled));
  }
  function load() {
    window.dataLayer = window.dataLayer || [];
    function gtag(){ window.dataLayer.push(arguments); }
    gtag('js', new Date());
    gtag('config', id, {allow_google_signals:false,allow_ad_personalization_signals:false});
    const s = document.createElement('script');
    s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + id;
    document.head.appendChild(s);
  }
  button.onclick = () => {
    enabled = !enabled;
    try { localStorage.setItem(key, enabled ? 'yes' : 'no'); } catch {}
    update();
    if (enabled) load();
    else {
      window['ga-disable-'+id] = true;
      for (const name of ['_ga','_ga_'+id.slice(2)]) {
        document.cookie = name+'=;Max-Age=0;Path=/';
        document.cookie = name+'=;Max-Age=0;Path=/;Domain=ffyyytt.github.io';
      }
      location.reload();
    }
  };
  document.body.appendChild(button);
  update();
  if (enabled) load();
})();
