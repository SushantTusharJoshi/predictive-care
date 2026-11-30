// The de-identified mark on <html>, set before first paint from what sign-in stored, so the banner in the nav is
// laid out from the first frame and nothing moves when the page hydrates. Display only; GET /auth/me then sets or
// clears the mark from the server's answer (components/Nav.tsx).
//
// This module must stay free of 'use client': app/layout.tsx (a server component) puts the script in <head>.
// Imported from a client module instead, the string reaches the browser as a client reference that resolves only
// once that chunk has loaded, and when it is late the <head> hydrates out of step and React throws error 418.
export const DEID_ATTR = 'data-deidentified';
export const DEID_INIT_SCRIPT = `try{if(localStorage.getItem('token')&&localStorage.getItem('role')==='admin')document.documentElement.setAttribute('${DEID_ATTR}','')}catch(e){}`;
