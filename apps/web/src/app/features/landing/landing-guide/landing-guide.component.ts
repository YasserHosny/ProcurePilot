import { ChangeDetectionStrategy, Component, computed } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

import { LANDING_GUIDES, injectLandingLocale } from '../landing-shots';
import { RevealDirective } from '../reveal.directive';

/**
 * "See it step by step": the product guide, a silent motion-graphics walk through the steps. It
 * plays only when the visitor starts it, and each language has its own recording.
 */
@Component({
  selector: 'app-landing-guide',
  standalone: true,
  imports: [RevealDirective, TranslatePipe],
  templateUrl: './landing-guide.component.html',
  styleUrl: './landing-guide.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LandingGuideComponent {
  private readonly locale = injectLandingLocale();

  readonly guide = computed(() => LANDING_GUIDES[this.locale()]);
}
