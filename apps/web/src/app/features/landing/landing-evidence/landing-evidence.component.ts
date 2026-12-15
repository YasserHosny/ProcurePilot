import { ChangeDetectionStrategy, Component } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

import { LANDING_SHOTS, landingShotSrc } from '../landing-shots';
import { RevealDirective } from '../reveal.directive';

/**
 * "Verified savings", the page's one night band: a calculated saving is not a verified one until
 * a person checks the evidence, shown beside the savings ledger.
 */
@Component({
  selector: 'app-landing-evidence',
  standalone: true,
  imports: [RevealDirective, TranslatePipe],
  templateUrl: './landing-evidence.component.html',
  styleUrl: './landing-evidence.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LandingEvidenceComponent {
  readonly ledger = LANDING_SHOTS.ledger;
  readonly ledgerSrc = landingShotSrc('ledger');
}
