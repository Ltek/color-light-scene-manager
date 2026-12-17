// Color Light & Scene Manager: a small loader on every Home Assistant page (an extra frontend module).
// The card normally loads as a Dashboard resource. A page opened before the resource existed (or before a restart
// that changed its URL) has no card: "Custom element doesn't exist: color-light-scene-card". This loads the card's
// code on such a page, and Home Assistant then draws the card by itself (it waits for the element to be defined).
// The card reloads the page once when Home Assistant has a newer build than the one running (CLM_LINK).
(async () => {
  if (window.__clscLoader) return;
  window.__clscLoader = true;
  const card = new URL(import.meta.url).searchParams.get("card");
  if (!card) return;
  const ha = () => document.querySelector("home-assistant");
  for (let i = 0; i < 120 && !ha()?.hass?.connection; i++) await new Promise((r) => setTimeout(r, 500));
  if (!ha()?.hass?.connection) return;
  await new Promise((r) => setTimeout(r, 1500)); // a dashboard loads the card from its resource by then
  if (customElements.get("color-light-scene-card")) return;
  try { await import(card); } catch (e) { console.warn("Color Light & Scene Manager: card not loaded", e); }
})();
