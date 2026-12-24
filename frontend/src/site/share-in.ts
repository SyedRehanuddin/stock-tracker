/** A link that another app's Share button sent here. It waits in memory until the person has signed in and added it. */
let waiting = '';
/** The phone opens the start page with the shared words in the address. They are taken out of it at once. */
export function receiveShared(place: Pick<Location, 'search' | 'pathname'> = window.location, tidy = (address: string) => window.history.replaceState(null, '', address)) {
  if (place.pathname !== '/' || !place.search) return;
  const given = new URLSearchParams(place.search), words = ['url', 'text', 'title'].map(name => given.get(name) ?? '').join(' ');
  const link = /https?:\/\/[^\s]+/i.exec(words)?.[0];
  if (!link) return;
  waiting = link.slice(0, 2048);
  tidy('/#/products');
}
export const takeShared = () => waiting;
export const doneSharing = () => { waiting = ''; };
