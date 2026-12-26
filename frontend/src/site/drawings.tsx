import type { ComponentType } from 'react';

// Shown where the shop's photo would be. Never a picture of some product: it would look like the real one.
/** A picture frame with the line from the logo in it. It only says that there is no photo: a box or a crossed-out picture would look like news about the product. */
const NoPhoto = () => <svg viewBox="0 0 200 170" fill="none" stroke="currentColor" opacity=".62" aria-hidden><rect x="24" y="24" width="152" height="122" rx="16" fill="currentColor" fillOpacity=".07" strokeWidth="8" /><path d="M28 78h38v36h42V88h32v24h32" strokeWidth="9" /><circle cx="134" cy="57" r="11" fill="currentColor" stroke="none" /></svg>;
/** The weekly summary is about every product, so it has a page of a calendar. */
const Week = () => <svg viewBox="0 0 200 170" fill="none" stroke="currentColor" opacity=".62" aria-hidden><rect x="32" y="30" width="136" height="120" rx="16" fill="currentColor" fillOpacity=".07" strokeWidth="8" /><path d="M32 62h136" strokeWidth="8" /><path d="M68 16v26M132 16v26" strokeWidth="9" strokeLinecap="round" /><path d="M52 86h28v30h32v-14h12" strokeWidth="9" /><circle cx="136" cy="102" r="12" fill="currentColor" stroke="none" /></svg>;
export const drawings: Record<string, ComponentType> & { none: ComponentType } = { week: Week, none: NoPhoto };
