import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import { environment } from '../../../../environments/environment';
import { I18nService } from '../../../core/i18n/i18n.service';
import { LandingPilotComponent } from './landing-pilot.component';

describe('LandingPilotComponent', () => {
  let component: LandingPilotComponent;
  let fixture: ComponentFixture<LandingPilotComponent>;
  let translate: TranslateService;

  beforeEach(async () => {
    localStorage.clear();

    await TestBed.configureTestingModule({
      imports: [LandingPilotComponent],
      providers: [provideTranslateService()],
    }).compileComponents();

    translate = TestBed.inject(TranslateService);
    TestBed.inject(I18nService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');

    fixture = TestBed.createComponent(LandingPilotComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it('creates the component', () => {
    expect(component).toBeTruthy();
  });

  it('heads the panel with its label, title and body', () => {
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.pilot-label')?.textContent?.trim()).toBe('Pilot');
    expect(el.querySelector('#pilot-heading')?.textContent?.trim()).toBe('Run a pilot with your purchasing team');
    expect(el.querySelector('.pilot-body')?.textContent).toContain('Pilot access is by invitation');
    expect(el.querySelector('section')?.getAttribute('aria-labelledby')).toBe('pilot-heading');
  });

  it('links the plain email address to the sales mailbox', () => {
    const link = fixture.debugElement.query(By.css('.pilot-email-link'));
    expect(link.nativeElement.getAttribute('href')).toBe(`mailto:${environment.salesEmail}`);
    expect(link.nativeElement.textContent).toContain('Or email');
    expect(link.nativeElement.textContent).toContain(environment.salesEmail);
  });

  it('renders the four questions in full, each as a heading with its answer', () => {
    const faqRows = fixture.debugElement.queryAll(By.css('.faq-row'));
    expect(faqRows.length).toBe(4);
    expect(faqRows.length).toBe(component.faqItems.length);
    for (const row of faqRows) {
      const question = row.query(By.css('h3.faq-question'));
      expect(question).toBeTruthy();
      expect(question.nativeElement.textContent.trim().endsWith('?')).toBeTrue();
      const answer = row.query(By.css('p.faq-answer'));
      expect(answer).toBeTruthy();
      expect(answer.nativeElement.textContent.trim().length).toBeGreaterThan(0);
    }
    expect(faqRows[2].nativeElement.textContent).toContain('a person on your team approves every purchase');
  });

  it('links WhatsApp to the sales number with a prefilled message', () => {
    const btn = fixture.debugElement.query(By.css('.pilot-whatsapp-btn'));
    expect(btn.nativeElement.getAttribute('href')).toBe(
      `https://wa.me/${environment.salesWhatsapp}?text=${encodeURIComponent(enCatalog.landing.pilot.whatsappMessage)}`,
    );
    expect(btn.nativeElement.getAttribute('target')).toBe('_blank');
    expect(btn.nativeElement.getAttribute('rel')).toContain('noopener');
    expect(btn.nativeElement.textContent).toContain('Message us on WhatsApp');
  });

  it('opens a menu of mail options, each carrying the same draft', () => {
    const { emailSubject, emailBody } = enCatalog.landing.pilot;
    const subject = encodeURIComponent(emailSubject);
    const body = encodeURIComponent(emailBody);
    const to = encodeURIComponent(environment.salesEmail);

    const cta = fixture.debugElement.query(By.css('.pilot-primary-btn'));
    expect(cta.nativeElement.textContent).toContain('Talk to us about a pilot');
    cta.nativeElement.click();
    fixture.detectChanges();

    const items = Array.from(document.querySelectorAll<HTMLAnchorElement>('a[mat-menu-item]'));
    expect(items.map((item) => item.getAttribute('href'))).toEqual([
      `https://mail.google.com/mail/?view=cm&fs=1&to=${to}&su=${subject}&body=${body}`,
      `https://outlook.office.com/mail/deeplink/compose?to=${to}&subject=${subject}&body=${body}`,
      `mailto:${environment.salesEmail}?subject=${subject}&body=${body}`,
    ]);
  });
});
