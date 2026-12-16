import { type Signal, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { TranslateService } from '@ngx-translate/core';
import { map } from 'rxjs/operators';

/** A product screen shown on the landing page: its file and pixel size. */
export interface LandingShot {
  readonly file: string;
  readonly width: number;
  readonly height: number;
}

/** A product screen with the address it is served from. */
export interface LandingShotView extends LandingShot {
  readonly src: string;
}

export type LandingLocale = 'en' | 'ar';

export type LandingShotId = 'hero' | 'quote' | 'split' | 'approval' | 'ledger' | 'evidence';

/**
 * The product screens: real captures of the general-purchasing demo workspace (office supplies,
 * EGP), taken once with the English interface and once with the Arabic one. Each language shows
 * its own set, under /landing/real/<language>/. All of it is demonstration data.
 */
export const LANDING_SHOTS: Readonly<Record<LandingLocale, Readonly<Record<LandingShotId, LandingShot>>>> = {
  en: {
    hero: { file: 'hero-split.webp', width: 1872, height: 780 },
    quote: { file: 'step-quote.webp', width: 2187, height: 1018 },
    split: { file: 'step-split.webp', width: 1872, height: 495 },
    approval: { file: 'step-approval.webp', width: 1272, height: 607 },
    ledger: { file: 'step-ledger.webp', width: 1872, height: 993 },
    evidence: { file: 'evidence.webp', width: 1572, height: 944 },
  },
  ar: {
    hero: { file: 'hero-split.webp', width: 1872, height: 780 },
    quote: { file: 'step-quote.webp', width: 2188, height: 1018 },
    split: { file: 'step-split.webp', width: 1872, height: 519 },
    approval: { file: 'step-approval.webp', width: 1272, height: 607 },
    ledger: { file: 'step-ledger.webp', width: 1872, height: 1005 },
    evidence: { file: 'evidence.webp', width: 1572, height: 944 },
  },
};

/** The phone screen exists as an English capture only, so only the English page shows it. */
export const LANDING_PHONE_SHOT: LandingShotView = {
  file: 'phone-approval.jpg',
  width: 780,
  height: 1576,
  src: '/landing/general/phone-approval.jpg',
};

/** The product guide: one video and its poster frame per language. */
export interface LandingGuide {
  readonly video: string;
  readonly poster: string;
  readonly width: number;
  readonly height: number;
}

export const LANDING_GUIDES: Readonly<Record<LandingLocale, LandingGuide>> = {
  en: { video: '/landing/guide/guide-en.mp4', poster: '/landing/guide/guide-en.webp', width: 1920, height: 1080 },
  ar: { video: '/landing/guide/guide-ar.mp4', poster: '/landing/guide/guide-ar.webp', width: 1920, height: 1080 },
};

export function landingShotSrc(id: LandingShotId, locale: LandingLocale): string {
  return `/landing/real/${locale}/${LANDING_SHOTS[locale][id].file}`;
}

export function landingShot(id: LandingShotId, locale: LandingLocale): LandingShotView {
  return { ...LANDING_SHOTS[locale][id], src: landingShotSrc(id, locale) };
}

/** The language the page is shown in, as a signal that follows the language toggle. */
export function injectLandingLocale(): Signal<LandingLocale> {
  const translate = inject(TranslateService);
  const language = toSignal<string | null, string | null>(
    translate.onLangChange.pipe(map((event) => event.lang)),
    { initialValue: translate.getCurrentLang() }
  );
  return computed(() => (language() === 'ar' ? 'ar' : 'en'));
}
