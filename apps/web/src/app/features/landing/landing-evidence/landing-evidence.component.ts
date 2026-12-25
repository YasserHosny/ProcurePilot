import { ChangeDetectionStrategy, Component, computed } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

import { injectLandingLocale, landingShot } from '../landing-shots';
import { RevealDirective } from '../reveal.directive';

/**
 * "Verified savings", the page's one night band: a calculated saving is not a verified one until
 * a person checks the evidence, shown beside the evidence page of one verified saving.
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
  private readonly locale = injectLandingLocale();
  readonly shot = computed(() => landingShot('evidence', this.locale()));
}
