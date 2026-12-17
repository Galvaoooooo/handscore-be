// Service worker de HandScore BE : rend l'appli installable et utilisable hors connexion.
//
// - La page et les données (data/*.json) : réseau d'abord, copie en cache si pas de réseau.
//   On voit donc toujours les derniers résultats dès qu'il y a du réseau.
// - Icônes et polices : cache d'abord (elles ne changent quasiment jamais).
//
// Changer CACHE (ex. "v2") force tous les téléphones à repartir d'un cache propre.
const CACHE = 'handscore-v1';
const SHELL = ['./', 'index.html', 'manifest.webmanifest', 'icons/icon-192.png', 'icons/apple-touch-icon.png', 'icons/favicon-32.png'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// Réseau d'abord ; si le réseau ne répond pas en 4 s (salle de sport, mauvais signal),
// on montre la copie en cache pendant que la version fraîche continue d'arriver.
async function networkFirst(request, event){
  const cache = await caches.open(CACHE);
  const fromCache = () => cache.match(request, {ignoreSearch: true})
    .then(r => r || (request.mode === 'navigate' ? cache.match('index.html') : undefined));

  const network = fetch(request, {cache: 'no-store'}).then(fresh => {
    if (fresh.ok) cache.put(request, fresh.clone());
    return fresh;
  });
  network.catch(() => {});        // erreur gérée plus bas
  if (event) event.waitUntil(network.catch(() => {}));  // laisse le cache se mettre à jour

  const slow = new Promise(resolve => setTimeout(resolve, 4000)).then(fromCache);
  try{
    const first = await Promise.race([network, slow.then(r => r || network)]);
    return first;
  }catch(err){
    const cached = await fromCache();
    if (cached) return cached;
    throw err;
  }
}

async function cacheFirst(request){
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  const fresh = await fetch(request);
  if (fresh.ok || fresh.type === 'opaque') cache.put(request, fresh.clone());
  return fresh;
}

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  const sameOrigin = url.origin === self.location.origin;

  if (url.hostname === 'fonts.googleapis.com' || url.hostname === 'fonts.gstatic.com'){
    event.respondWith(cacheFirst(req));
  } else if (sameOrigin && url.pathname.includes('/icons/')){
    event.respondWith(cacheFirst(req));
  } else if (sameOrigin){
    event.respondWith(networkFirst(req, event));
  }
});
