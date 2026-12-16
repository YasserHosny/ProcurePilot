import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { By } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import arCatalog from '../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../packages/i18n/en.json';
import { environment } from '../../../environments/environment';
import { I18nService } from '../../core/i18n/i18n.service';
import { CONTROL_FACTS, LANDING_SHOTS, LandingComponent, WORKFLOW_STEPS } from './landing.component';
import { ScreenshotDialogComponent } from './screenshot-dialog/screenshot-dialog.component';

/** U+2014 and U+2013: the page carries neither, in copy, alternative text or labels. */
const DASHES = /[—–]/;

describe('LandingComponent', () => {
  let component: LandingComponent;
  let fixture: ComponentFixture<LandingComponent>;
  let translate: TranslateService;
  let i18nService: I18nService;
  let dialogSpy: jasmine.SpyObj<MatDialog>;

  const text = (selector: string): string =>
    (fixture.debugElement.query(By.css(selector)).nativeElement as HTMLElement).textContent?.replace(/\s+/g, ' ').trim() ?? '';

  const useArabic = (): void => {
    i18nService.setLocale('ar');
    translate.use('ar');
    fixture.detectChanges();
  };

  beforeEach(async () => {
    localStorage.clear();
    dialogSpy = jasmine.createSpyObj('MatDialog', ['open']);
    dialogSpy.open.and.returnValue({} as MatDialogRef<unknown, unknown>);

    await TestBed.configureTestingModule({
      imports: [LandingComponent],
      providers: [
        provideRouter([]),
        provideTranslateService(),
        { provide: MatDialog, useValue: dialogSpy },
      ],
    })
      .compileComponents();

    translate = TestBed.inject(TranslateService);
    i18nService = TestBed.inject(I18nService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');

    fixture = TestBed.createComponent(LandingComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it('creates the component', () => {
    expect(component).toBeTruthy();
  });

  it('leads with the audience, the headline and the lede', () => {
    expect(text('.hero-eyebrow')).toBe(
      'For multi-branch companies and purchasing teams in Saudi Arabia and Egypt'
    );
    expect(text('.hero-headline')).toBe("The cheapest quote isn't always the cheapest order.");
    expect(text('.hero-lede')).toContain('A person on your team approves every purchase.');
    expect(text('.hero-note')).toBe('Invitation-only pilot. Free for the agreed pilot period.');
  });

  it('establishes the hero CTA hierarchy: pilot first, product screens second', () => {
    const primaryBtn = fixture.debugElement.query(By.css('.hero-primary-btn'));
    expect(primaryBtn).toBeTruthy();
    expect(primaryBtn.nativeElement.textContent.trim()).toBe('Talk to us about a pilot');
    expect(primaryBtn.nativeElement.getAttribute('href')).toBe('#pilot');

    const secondaryBtn = fixture.debugElement.query(By.css('.hero-secondary-btn'));
    expect(secondaryBtn).toBeTruthy();
    expect(secondaryBtn.nativeElement.textContent.trim()).toBe('See the product screens');
    expect(secondaryBtn.nativeElement.getAttribute('href')).toBe('#product');

    expect(fixture.debugElement.query(By.css('#product'))).toBeTruthy();
    expect(fixture.debugElement.query(By.css('app-landing-pilot#pilot'))).toBeTruthy();
  });

  it('offers the three section links and the pilot button in the navigation', () => {
    const links = fixture.debugElement.queryAll(By.css('.header-nav-link'));
    expect(links.map((link) => link.nativeElement.getAttribute('href'))).toEqual(['#product', '#how', '#pilot']);
    expect(links.map((link) => link.nativeElement.textContent.trim())).toEqual(['Product', 'How it works', 'Pilot']);
    expect(fixture.debugElement.query(By.css('#how'))).toBeTruthy();

    const pilotBtn = fixture.debugElement.query(By.css('.header-pilot-btn'));
    expect(pilotBtn.nativeElement.getAttribute('href')).toBe('#pilot');
    expect(pilotBtn.nativeElement.textContent.trim()).toBe('Talk to us about a pilot');
  });

  it('takes the compact navigation form once the page is scrolled', () => {
    const header = fixture.debugElement.query(By.css('.landing-header')).nativeElement as HTMLElement;
    const scrollY = spyOnProperty(window, 'scrollY', 'get').and.returnValue(0);

    component.onWindowScroll();
    fixture.detectChanges();
    expect(header.classList).not.toContain('is-scrolled');

    scrollY.and.returnValue(400);
    component.onWindowScroll();
    fixture.detectChanges();
    expect(header.classList).toContain('is-scrolled');
  });

  it('points all Iron Systems links to https://www.iron-sys.com/ with rel noopener', () => {
    const ironLinks = fixture.debugElement.queryAll(By.css('a[href="https://www.iron-sys.com/"]'));
    expect(ironLinks.length).toBeGreaterThanOrEqual(3);
    for (const link of ironLinks) {
      expect(link.nativeElement.getAttribute('rel')).toContain('noopener');
      expect(link.nativeElement.getAttribute('target')).toBe('_blank');
    }
  });

  it('shows the hero screen, a real capture in the page language, with its size and a caption', () => {
    const heroImg = fixture.debugElement.query(By.css('.hero-preview-image')).nativeElement as HTMLImageElement;
    expect(heroImg.getAttribute('src')).toBe('/landing/real/en/hero-split.webp');
    expect(heroImg.getAttribute('width')).toBe(String(LANDING_SHOTS.en.hero.width));
    expect(heroImg.getAttribute('height')).toBe(String(LANDING_SHOTS.en.hero.height));
    expect(heroImg.getAttribute('alt')).toContain('demonstration data');
    expect(text('.hero-shot-label')).toBe('Basket split · Demonstration data');
    expect(text('.hero-shot-note')).toBe('Real screens with synthetic data');
  });

  it('states the problem in two parts, the second one emphasised', () => {
    expect(text('.problem-statement')).toContain('Someone copies them into Excel by hand.');
    expect(text('.problem-close')).toBe('When a saving is reported, nobody can check it.');
  });

  it('renders the four workflow steps, each with its number, copy and screen', () => {
    const steps = fixture.debugElement.queryAll(By.css('.workflow-step'));
    expect(steps.length).toBe(4);
    expect(WORKFLOW_STEPS.length).toBe(4);

    steps.forEach((step, i) => {
      expect(step.query(By.css('.workflow-step-num')).nativeElement.textContent.trim()).toBe(`Step 0${i + 1}`);
      expect(step.query(By.css('.step-title')).nativeElement.textContent.trim().length).toBeGreaterThan(0);
      expect(step.query(By.css('.step-description')).nativeElement.textContent.trim().length).toBeGreaterThan(0);

      const shot = LANDING_SHOTS.en[WORKFLOW_STEPS[i].shot];
      const img = step.query(By.css('.step-shot-image')).nativeElement as HTMLImageElement;
      expect(img.getAttribute('src')).toBe(`/landing/real/en/${shot.file}`);
      expect(img.getAttribute('width')).toBe(String(shot.width));
      expect(img.getAttribute('height')).toBe(String(shot.height));
      expect(img.getAttribute('alt')?.length).toBeGreaterThan(20);
    });
    expect(steps.map((step) => step.query(By.css('.step-title')).nativeElement.textContent.trim())).toEqual([
      'Quotes arrive',
      'Compare pack for pack',
      'A person approves',
      'The saving is checked',
    ]);
  });

  it('labels every product screen as demonstration data, in English and in Arabic', () => {
    const captions = (): string[] =>
      fixture.debugElement
        .queryAll(By.css('.shot-caption, .hero-shot-label'))
        .map((caption) => caption.nativeElement.textContent.trim());

    // hero + four steps + verified savings + phone
    expect(captions().length).toBe(7);
    for (const caption of captions()) {
      expect(caption).toContain('Demonstration data');
    }
    expect(fixture.debugElement.queryAll(By.css('figure img')).length).toBe(7);
    expect(text('.guide-caption')).toBe('Product guide · Demonstration data');

    // The Arabic page has no phone screen: there is no Arabic capture of it.
    useArabic();
    expect(captions().length).toBe(6);
    for (const caption of captions()) {
      expect(caption).toContain('بيانات توضيحية');
    }
    expect(fixture.debugElement.queryAll(By.css('figure img')).length).toBe(6);
    expect(text('.guide-caption')).toBe('شرح المنتج · بيانات توضيحية');
  });

  it('places the guide video after the four steps, one recording per language, started only by the visitor', () => {
    const sections = fixture.debugElement
      .queryAll(By.css('main > section, main > * > section'))
      .map((section) => section.nativeElement.id);
    expect(sections.indexOf('guide')).toBe(sections.indexOf('how') + 1);
    expect(text('#guide-heading')).toBe('See it step by step');

    const video = (): HTMLVideoElement =>
      fixture.debugElement.query(By.css('video.guide-video')).nativeElement as HTMLVideoElement;
    expect(video().getAttribute('src')).toBe('/landing/guide/guide-en.mp4');
    expect(video().getAttribute('poster')).toBe('/landing/guide/guide-en.webp');
    expect(video().hasAttribute('autoplay')).toBeFalse();

    useArabic();
    expect(text('#guide-heading')).toBe('شاهد الخطوات');
    expect(video().getAttribute('src')).toBe('/landing/guide/guide-ar.mp4');
    expect(video().getAttribute('poster')).toBe('/landing/guide/guide-ar.webp');
  });

  it('enlarge opens the dialog on the step that was clicked, with all four screens', () => {
    const enlargeBtns = fixture.debugElement.queryAll(By.css('.shot-enlarge-btn'));
    expect(enlargeBtns.length).toBe(4);
    expect(enlargeBtns[1].nativeElement.getAttribute('aria-label')).toBe(
      'Enlarge screenshot: Basket split · Demonstration data'
    );

    enlargeBtns[1].nativeElement.click();

    expect(dialogSpy.open).toHaveBeenCalledWith(
      ScreenshotDialogComponent,
      jasmine.objectContaining({
        data: jasmine.objectContaining({
          initialIndex: 1,
          src: '/landing/real/en/step-split.webp',
          caption: 'Basket split · Demonstration data',
        }),
        restoreFocus: true,
      })
    );
    const data = dialogSpy.open.calls.mostRecent().args[1]?.data as { items: { src: string }[] };
    expect(data.items.map((item) => item.src)).toEqual(
      WORKFLOW_STEPS.map((step) => `/landing/real/en/${LANDING_SHOTS.en[step.shot].file}`)
    );
  });

  it('sets verified savings apart: the accent on the second half of the heading, the evidence screen beside it', () => {
    expect(text('#evidence-heading')).toBe('Calculated saving is not yet verified saving.');
    expect(text('.evidence-accent')).toBe('verified saving.');
    expect(text('.evidence-body')).toContain('only after someone on your team checks the evidence');
    expect(text('.evidence-second-point')).toBe(
      'Automation prepares the comparison. A person on your team approves the purchase.'
    );
    const img = fixture.debugElement.query(By.css('.evidence-shot-image')).nativeElement as HTMLImageElement;
    expect(img.getAttribute('src')).toBe('/landing/real/en/evidence.webp');
  });

  it('lists the six control facts as terms with their descriptions, and the phone screen', () => {
    const facts = fixture.debugElement.queryAll(By.css('.control-fact'));
    expect(facts.length).toBe(6);
    expect(CONTROL_FACTS.length).toBe(6);
    expect(facts.map((fact) => fact.query(By.css('dt')).nativeElement.textContent.trim())).toEqual([
      'Approval',
      'Budget',
      'Phone',
      'Languages',
      'Currencies',
      'Data',
    ]);
    for (const fact of facts) {
      expect(fact.query(By.css('dd')).nativeElement.textContent.trim().length).toBeGreaterThan(0);
    }
    const phone = fixture.debugElement.query(By.css('.control-phone-image')).nativeElement as HTMLImageElement;
    expect(phone.getAttribute('src')).toBe('/landing/general/phone-approval.jpg');
  });

  it('names Iron Systems as the maker, with its line and link', () => {
    expect(text('.maker-name')).toBe('Iron Systems');
    expect(text('.maker-tagline')).toBe('Intelligence, Engineered.');
    expect(text('.byline-text')).toContain('ProcurePilot is built by Iron Systems, an engineering-first software house');
    expect(text('.byline-link')).toBe('iron-sys.com');
  });

  it('closes with the pilot panel: the mail options and the four questions', () => {
    const pilotBtn = fixture.debugElement.query(By.css('.pilot-primary-btn'));
    expect(pilotBtn.nativeElement.textContent).toContain('Talk to us about a pilot');

    pilotBtn.nativeElement.click();
    fixture.detectChanges();
    const mailto = document.querySelector('a[mat-menu-item][href^="mailto:"]');
    expect(mailto?.getAttribute('href')).toContain(`mailto:${environment.salesEmail}`);
    expect(mailto?.getAttribute('href')).toContain('subject=ProcurePilot%20pilot%20access%20request');

    const faqRows = fixture.debugElement.queryAll(By.css('.faq-row'));
    expect(faqRows.length).toBe(component.faqItems.length);
    expect(faqRows.length).toBe(4);
  });

  it('points the sign-in links to /auth/sign-in', () => {
    const headerSignIn = fixture.debugElement.query(By.css('.header-signin-btn'));
    expect(headerSignIn).toBeTruthy();
    expect(
      headerSignIn.nativeElement.getAttribute('routerLink') ??
        headerSignIn.nativeElement.getAttribute('href')
    ).toMatch(/\/auth\/sign-in/);

    const footerSignIn = fixture.debugElement.query(By.css('.footer-signin-link'));
    expect(footerSignIn).toBeTruthy();
    expect(
      footerSignIn.nativeElement.getAttribute('routerLink') ??
        footerSignIn.nativeElement.getAttribute('href')
    ).toMatch(/\/auth\/sign-in/);
  });

  it('renders the footer with sales mailto, legal links, maker link, and copyright line', () => {
    const contactLink = fixture.debugElement.query(By.css('.footer-support-link'));
    expect(contactLink).toBeTruthy();
    expect(contactLink.nativeElement.getAttribute('href')).toBe(`mailto:${environment.salesEmail}`);
    expect(contactLink.nativeElement.textContent).toContain(environment.salesEmail);

    const legalLinks = fixture.debugElement.queryAll(By.css('.footer-legal-link'));
    expect(legalLinks.length).toBe(2);
    expect(legalLinks[0].nativeElement.getAttribute('routerLink') ?? legalLinks[0].nativeElement.getAttribute('href')).toMatch(/\/privacy/);
    expect(legalLinks[0].nativeElement.textContent.trim()).toBe('Privacy');
    expect(legalLinks[1].nativeElement.getAttribute('routerLink') ?? legalLinks[1].nativeElement.getAttribute('href')).toMatch(/\/terms/);
    expect(legalLinks[1].nativeElement.textContent.trim()).toBe('Terms');

    expect(fixture.debugElement.query(By.css('.footer-maker-link')).nativeElement.textContent).toContain('Built by');

    const copyright = fixture.debugElement.query(By.css('.footer-copyright'));
    expect(copyright).toBeTruthy();
    expect(copyright.nativeElement.textContent.trim()).toBe('© 2026 ProcurePilot. All rights reserved.');
  });

  it('renders the Arabic copy and the Arabic captures when the language changes', () => {
    useArabic();

    expect(component.currentLocale()).toBe('ar');
    expect(component.isRtl()).toBeTrue();
    expect(text('.hero-headline')).toBe('أرخص عرض سعر ليس دائمًا أرخص طلبية.');
    expect(text('.hero-primary-btn')).toBe('تواصل معنا عن التجربة');
    expect(text('#evidence-heading')).toBe('التوفير المحتسب لا يعني أنه تم التحقق منه.');

    const heroImg = fixture.debugElement.query(By.css('.hero-preview-image')).nativeElement as HTMLImageElement;
    expect(heroImg.getAttribute('src')).toBe('/landing/real/ar/hero-split.webp');
    expect(heroImg.getAttribute('alt')).toContain('بيانات توضيحية');
    expect(text('.hero-shot-label')).toBe('تقسيم السلة · بيانات توضيحية');
    expect(fixture.debugElement.query(By.css('.control-phone'))).toBeNull();
  });

  it('carries no em dash or en dash in its copy, alternative text or labels, in either language', () => {
    const offenders = (): string[] => {
      const root = fixture.nativeElement as HTMLElement;
      const strings = [
        root.textContent ?? '',
        ...Array.from(root.querySelectorAll('[alt]')).map((el) => el.getAttribute('alt') ?? ''),
        ...Array.from(root.querySelectorAll('[aria-label]')).map((el) => el.getAttribute('aria-label') ?? ''),
        ...Array.from(root.querySelectorAll('[title]')).map((el) => el.getAttribute('title') ?? ''),
      ];
      return strings.filter((value) => DASHES.test(value));
    };

    expect(offenders()).toEqual([]);
    useArabic();
    expect(offenders()).toEqual([]);
  });
});
