/* ==========================================================================
   Handoff (handoff-browser) — Frontend Module Entrypoint
   Uses dynamic import() so `node --check web/app.js` passes on all Node versions.
   ========================================================================== */

import('./js/main.js')
  .then(({ boot }) => boot())
  .catch((err) => {
    console.error('[Handoff] Failed to boot application:', err);
  });
