import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { environment } from '../../../../environments/environment';
import { I18nService } from '../../../core/i18n/i18n.service';
import { LandingMailMenuComponent } from '../landing-mail-menu/landing-mail-menu.component';

export interface FaqItem {
  readonly id: string;
  readonly qKey: string;
  readonly aKey: string;
}

export const FAQ_ITEMS: readonly FaqItem[] = [
  { id: 'q1', qKey: 'landing.pilot.q1', aKey: 'landing.pilot.a1' },
  { id: 'q2', qKey: 'landing.pilot.q2', aKey: 'landing.pilot.a2' },
  { id: 'q3', qKey: 'landing.pilot.q3', aKey: 'landing.pilot.a3' },
  { id: 'q4', qKey: 'landing.pilot.q4', aKey: 'landing.pilot.a4' },
];

/**
 * The pilot panel that closes the landing page: how to reach us (a ready email draft, WhatsApp,
 * the plain address) beside the four questions people ask first.
 */
@Component({
  selector: 'app-landing-pilot',
  standalone: true,
  imports: [LandingMailMenuComponent, MatIconModule, MatMenuModule, TranslatePipe],
  templateUrl: './landing-pilot.component.html',
  styleUrl: './landing-pilot.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LandingPilotComponent {
  private readonly translate = inject(TranslateService);
  readonly i18n = inject(I18nService);

  readonly salesEmail = environment.salesEmail;
  readonly salesMailto = `mailto:${environment.salesEmail}`;
  readonly faqItems = FAQ_ITEMS;

  readonly whatsappLink = computed(() => {
    this.i18n.currentLocale();
    const text = this.translate.instant('landing.pilot.whatsappMessage');
    return `https://wa.me/${environment.salesWhatsapp}?text=${encodeURIComponent(text)}`;
  });
}
