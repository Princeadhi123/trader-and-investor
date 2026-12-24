// Before anything is drawn, so that the page never flashes in the other mode. The choice is made in src/theme.js
try {
  var choice = localStorage.getItem('theme') || 'dark'
  if (choice === 'system') choice = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  document.documentElement.dataset.theme = choice === 'light' ? 'light' : 'dark'
} catch (e) { /* no storage: dark */ }
