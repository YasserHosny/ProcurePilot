import { ChangeDetectionStrategy, Component, computed } from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';

import { LANDING_PHONE_SHOT, injectLandingLocale } from '../landing-shots';
import { RevealDirective } from '../reveal.directive';

export interface ControlFact {
  readonly id: string;
  readonly termKey: string;
  readonly bodyKey: string;
}

export const CONTROL_FACTS: readonly ControlFact[] = [
  { id: 'approval', termKey: 'landing.control.fact1Term', bodyKey: 'landing.control.fact1Body' },
  { id: 'budget', termKey: 'landing.control.fact2Term', bodyKey: 'landing.control.fact2Body' },
  { id: 'phone', termKey: 'landing.control.fact3Term', bodyKey: 'landing.control.fact3Body' },
  { id: 'languages', termKey: 'landing.control.fact4Term', bodyKey: 'landing.control.fact4Body' },
  { id: 'currencies', termKey: 'landing.control.fact5Term', bodyKey: 'landing.control.fact5Body' },
  { id: 'data', termKey: 'landing.control.fact6Term', bodyKey: 'landing.control.fact6Body' },
];

/**
 * "Control": six plain facts about who decides and what the product works with. The English page
 * adds the phone screen; there is no Arabic capture of it, so the Arabic page shows the facts alone.
 */
@Component({
  selector: 'app-landing-control',
  standalone: true,
  imports: [RevealDirective, TranslatePipe],
  templateUrl: './landing-control.component.html',
  styleUrl: './landing-control.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LandingControlComponent {
  readonly facts = CONTROL_FACTS;
  private readonly locale = injectLandingLocale();

  readonly phone = LANDING_PHONE_SHOT;
  readonly showPhone = computed(() => this.locale() === 'en');
}
