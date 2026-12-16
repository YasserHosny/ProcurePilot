import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import { LANDING_GUIDES } from '../landing-shots';
import { LandingGuideComponent } from './landing-guide.component';

describe('LandingGuideComponent', () => {
  let component: LandingGuideComponent;
  let fixture: ComponentFixture<LandingGuideComponent>;
  let translate: TranslateService;

  const video = (): HTMLVideoElement =>
    fixture.debugElement.query(By.css('video.guide-video')).nativeElement as HTMLVideoElement;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [LandingGuideComponent],
      providers: [provideTranslateService()],
    }).compileComponents();

    translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');

    fixture = TestBed.createComponent(LandingGuideComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('creates the component', () => {
    expect(component).toBeTruthy();
  });

  it('heads the section and anchors it', () => {
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('section#guide')?.getAttribute('aria-labelledby')).toBe('guide-heading');
    expect(el.querySelector('.guide-label')?.textContent?.trim()).toBe('Guide');
    expect(el.querySelector('#guide-heading')?.textContent?.trim()).toBe('See it step by step');
    expect(el.querySelector('.guide-intro')?.textContent?.trim()).toBe(
      'Seven steps in a little over a minute, from the request for quotes to the verified saving.'
    );
  });

  it('shows the English recording with its poster, controls and a demonstration caption', () => {
    expect(video().getAttribute('src')).toBe(LANDING_GUIDES.en.video);
    expect(video().getAttribute('src')).toBe('/landing/guide/guide-en.mp4');
    expect(video().getAttribute('poster')).toBe('/landing/guide/guide-en.webp');
    expect(video().getAttribute('width')).toBe('1920');
    expect(video().getAttribute('height')).toBe('1080');
    expect(video().getAttribute('aria-label')).toContain('demonstration data');
    expect(video().controls).toBeTrue();
    expect((fixture.nativeElement as HTMLElement).querySelector('figcaption')?.textContent?.trim()).toBe(
      'Product guide · Demonstration data'
    );
  });

  it('waits for the visitor: no autoplay, muted, and only the metadata is fetched up front', () => {
    expect(video().hasAttribute('autoplay')).toBeFalse();
    expect(video().autoplay).toBeFalse();
    expect(video().muted).toBeTrue();
    expect(video().getAttribute('preload')).toBe('metadata');
    expect(video().hasAttribute('playsinline')).toBeTrue();
  });

  it('switches to the Arabic recording, poster and copy when the page is in Arabic', () => {
    translate.use('ar');
    fixture.detectChanges();

    expect(video().getAttribute('src')).toBe('/landing/guide/guide-ar.mp4');
    expect(video().getAttribute('poster')).toBe('/landing/guide/guide-ar.webp');
    expect(video().getAttribute('aria-label')).toContain('بيانات توضيحية');
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#guide-heading')?.textContent?.trim()).toBe('شاهد الخطوات');
    expect(el.querySelector('figcaption')?.textContent?.trim()).toBe('شرح المنتج · بيانات توضيحية');
  });
});
