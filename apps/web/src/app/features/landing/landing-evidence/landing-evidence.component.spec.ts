import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import { I18nService } from '../../../core/i18n/i18n.service';
import { LandingEvidenceComponent } from './landing-evidence.component';

describe('LandingEvidenceComponent', () => {
  let component: LandingEvidenceComponent;
  let fixture: ComponentFixture<LandingEvidenceComponent>;
  let translate: TranslateService;

  beforeEach(async () => {
    localStorage.clear();

    await TestBed.configureTestingModule({
      imports: [LandingEvidenceComponent],
      providers: [provideTranslateService()],
    }).compileComponents();

    translate = TestBed.inject(TranslateService);
    TestBed.inject(I18nService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');

    fixture = TestBed.createComponent(LandingEvidenceComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    localStorage.clear();
  });

  it('creates the component', () => {
    expect(component).toBeTruthy();
  });

  it('sets the accent on the second half of the heading and shows the evidence screen as demonstration data', () => {
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#evidence-heading')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      'Calculated saving is not yet verified saving.'
    );
    expect(el.querySelector('.evidence-accent')?.textContent?.trim()).toBe('verified saving.');
    expect(el.querySelector('.evidence-second-point')?.textContent?.trim()).toBe(
      'Automation prepares the comparison. A person on your team approves the purchase.'
    );

    const img = fixture.debugElement.query(By.css('.evidence-shot-image')).nativeElement as HTMLImageElement;
    expect(img.getAttribute('src')).toBe('/landing/real/en/evidence.webp');
    expect(img.getAttribute('width')).toBe('1572');
    expect(img.getAttribute('height')).toBe('944');
    expect(img.getAttribute('alt')).toContain('demonstration data');
    expect(el.querySelector('.shot-caption')?.textContent?.trim()).toBe('Saving evidence · Demonstration data');
  });

  it('shows the Arabic capture and caption when the page is in Arabic', () => {
    translate.use('ar');
    fixture.detectChanges();

    const img = fixture.debugElement.query(By.css('.evidence-shot-image')).nativeElement as HTMLImageElement;
    expect(img.getAttribute('src')).toBe('/landing/real/ar/evidence.webp');
    expect(img.getAttribute('alt')).toContain('بيانات توضيحية');
    expect((fixture.nativeElement as HTMLElement).querySelector('.shot-caption')?.textContent?.trim()).toBe(
      'أدلة التوفير · بيانات توضيحية'
    );
  });
});
