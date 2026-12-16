import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import { LANDING_PHONE_SHOT } from '../landing-shots';
import { CONTROL_FACTS, LandingControlComponent } from './landing-control.component';

describe('LandingControlComponent', () => {
  let component: LandingControlComponent;
  let fixture: ComponentFixture<LandingControlComponent>;
  let translate: TranslateService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [LandingControlComponent],
      providers: [provideTranslateService()],
    }).compileComponents();

    translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');

    fixture = TestBed.createComponent(LandingControlComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('creates the component', () => {
    expect(component).toBeTruthy();
  });

  it('heads the section with its label and title', () => {
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('section')?.getAttribute('aria-labelledby')).toBe('control-heading');
    expect(el.querySelector('.control-label')?.textContent?.trim()).toBe('Control');
    expect(el.querySelector('#control-heading')?.textContent?.trim()).toBe('A person on your team stays in control.');
  });

  it('lists the six facts as a description list, term then description', () => {
    const list = fixture.debugElement.query(By.css('dl.control-facts'));
    expect(list).toBeTruthy();
    const facts = list.queryAll(By.css('.control-fact'));
    expect(facts.length).toBe(CONTROL_FACTS.length);
    expect(facts.length).toBe(6);

    const pairs = facts.map((fact) => [
      fact.query(By.css('dt')).nativeElement.textContent.trim(),
      fact.query(By.css('dd')).nativeElement.textContent.trim(),
    ]);
    expect(pairs[0]).toEqual([
      'Approval',
      'A person on your team approves every purchase. Nothing is ordered before that approval.',
    ]);
    expect(pairs[4]).toEqual([
      'Currencies',
      "Works in Saudi riyals and Egyptian pounds, with each country's VAT.",
    ]);
    expect(pairs.map((pair) => pair[0])).toEqual(['Approval', 'Budget', 'Phone', 'Languages', 'Currencies', 'Data']);
  });

  it('shows the phone screen with its size and a demonstration caption on the English page', () => {
    const img = fixture.debugElement.query(By.css('.control-phone-image')).nativeElement as HTMLImageElement;
    expect(img.getAttribute('src')).toBe('/landing/general/phone-approval.jpg');
    expect(img.getAttribute('width')).toBe(String(LANDING_PHONE_SHOT.width));
    expect(img.getAttribute('height')).toBe(String(LANDING_PHONE_SHOT.height));
    expect(img.getAttribute('alt')).toContain('demonstration data');
    expect(fixture.nativeElement.querySelector('figcaption').textContent.trim()).toBe(
      'Approval on a phone · Demonstration data'
    );
  });

  it('leaves the phone screen out on the Arabic page, where no Arabic capture exists', () => {
    expect(fixture.debugElement.query(By.css('.control-grid')).nativeElement.classList).not.toContain('is-facts-only');

    translate.use('ar');
    fixture.detectChanges();

    expect(fixture.debugElement.query(By.css('.control-phone'))).toBeNull();
    expect(fixture.debugElement.query(By.css('.control-grid')).nativeElement.classList).toContain('is-facts-only');
    expect(fixture.debugElement.queryAll(By.css('.control-fact')).length).toBe(6);
  });

  it('translates the facts to Arabic', () => {
    translate.use('ar');
    fixture.detectChanges();

    const terms = fixture.debugElement.queryAll(By.css('dt')).map((term) => term.nativeElement.textContent.trim());
    expect(terms).toEqual(['الاعتماد', 'الميزانية', 'الهاتف', 'اللغات', 'العملات', 'البيانات']);
    expect(fixture.nativeElement.querySelector('#control-heading').textContent.trim()).toBe(
      'شخص من فريقك يبقى صاحب القرار.'
    );
  });
});
