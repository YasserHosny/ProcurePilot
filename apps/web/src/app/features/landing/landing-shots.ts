/** A product screen shown on the landing page: the file under /landing/general/ and its pixel size. */
export interface LandingShot {
  readonly file: string;
  readonly width: number;
  readonly height: number;
}

export type LandingShotId = 'hero' | 'responses' | 'split' | 'approval' | 'ledger' | 'phone';

/**
 * The product screens, all demonstration data from the general-purchasing demo workspace
 * (office supplies, EGP, English interface). Both languages show the same screens until
 * Arabic captures of general data exist; captions and alternative text are translated.
 */
export const LANDING_SHOTS: Readonly<Record<LandingShotId, LandingShot>> = {
  hero: { file: 'hero-compare.png', width: 1248, height: 520 },
  responses: { file: 'step-responses.png', width: 1224, height: 688 },
  split: { file: 'step-split.png', width: 1224, height: 502 },
  approval: { file: 'step-approval.png', width: 1124, height: 632 },
  ledger: { file: 'step-ledger.png', width: 1224, height: 688 },
  phone: { file: 'phone-approval.jpg', width: 780, height: 1576 },
};

export function landingShotSrc(id: LandingShotId): string {
  return `/landing/general/${LANDING_SHOTS[id].file}`;
}
