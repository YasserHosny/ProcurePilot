import { ChangeDetectionStrategy, Component, HostListener, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';

import { environment } from '../../../environments/environment';
import { I18nService } from '../../core/i18n/i18n.service';
import { BrandLogoComponent } from '../../layout/brand-logo/brand-logo.component';
import { LanguageToggleComponent } from '../../layout/language-toggle/language-toggle.component';
import { CONTROL_FACTS, type ControlFact, LandingControlComponent } from './landing-control/landing-control.component';
import { LandingEvidenceComponent } from './landing-evidence/landing-evidence.component';
import { LandingGuideComponent } from './landing-guide/landing-guide.component';
import { FAQ_ITEMS, type FaqItem, LandingPilotComponent } from './landing-pilot/landing-pilot.component';
import {
  LANDING_SHOTS,
  type LandingShot,
  type LandingShotId,
  injectLandingLocale,
  landingShot,
} from './landing-shots';
import {
  LandingWorkflowComponent,
  WORKFLOW_STEPS,
  type WorkflowStep,
} from './landing-workflow/landing-workflow.component';
import { RevealDirective } from './reveal.directive';

export { CONTROL_FACTS, FAQ_ITEMS, LANDING_SHOTS, WORKFLOW_STEPS };
export type { ControlFact, FaqItem, LandingShot, LandingShotId, WorkflowStep };

/** Past this scroll offset the navigation bar takes its compact, frosted form. */
const NAV_SCROLLED_AT_PX = 160;

/**
 * The public landing page (the Ledger redesign): navigation, hero, the problem and the maker card
 * here; how it works, the guide video, verified savings, control and the pilot panel each in their
 * own component.
 */
@Component({
  selector: 'app-landing',
  standalone: true,
  imports: [
    BrandLogoComponent,
    LanguageToggleComponent,
    LandingControlComponent,
    LandingEvidenceComponent,
    LandingGuideComponent,
    LandingPilotComponent,
    LandingWorkflowComponent,
    RevealDirective,
    RouterLink,
    TranslatePipe,
  ],
  templateUrl: './landing.component.html',
  styleUrl: './landing.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LandingComponent {
  readonly i18n = inject(I18nService);

  readonly salesEmail = environment.salesEmail;
  readonly salesMailto = `mailto:${environment.salesEmail}`;
  readonly currentLocale = this.i18n.currentLocale;
  readonly isRtl = this.i18n.isRtl;

  readonly faqItems = FAQ_ITEMS;
  private readonly shotLocale = injectLandingLocale();
  /** The hero screen, captured in the language the page is shown in. */
  readonly heroShot = computed(() => landingShot('hero', this.shotLocale()));

  readonly navScrolled = signal(false);

  @HostListener('window:scroll')
  onWindowScroll(): void {
    this.navScrolled.set(window.scrollY > NAV_SCROLLED_AT_PX);
  }
}
