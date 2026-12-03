import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { DomSanitizer } from '@angular/platform-browser';
import { provideNoopAnimations } from '@angular/platform-browser/animations';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import { QuotationImageViewerComponent } from './quotation-image-viewer.component';

/** PPS-264: a photo quote opened full size from review, to read its line items. */
describe('QuotationImageViewerComponent', () => {
  let fixture: ComponentFixture<QuotationImageViewerComponent>;
  let translate: TranslateService;
  let close: jasmine.Spy;
  const viewer = enCatalog.quotations.review.preview.viewer;

  beforeEach(async () => {
    close = jasmine.createSpy('close');
    await TestBed.configureTestingModule({
      imports: [QuotationImageViewerComponent],
      providers: [
        provideTranslateService(),
        provideNoopAnimations(),
        { provide: MatDialogRef, useValue: { close } },
        {
          provide: MAT_DIALOG_DATA,
          useFactory: () => ({
            src: TestBed.inject(DomSanitizer).bypassSecurityTrustResourceUrl('https://storage.example.test/quote.jpg'),
            name: 'IMG-20261203-WA0031.jpg',
          }),
        },
      ],
    }).compileComponents();
    translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');
    fixture = TestBed.createComponent(QuotationImageViewerComponent);
    fixture.detectChanges();
  });

  const root = (): HTMLElement => fixture.nativeElement as HTMLElement;
  const img = (): HTMLImageElement => root().querySelector('img.viewer-image')!;
  const button = (label: string): HTMLButtonElement =>
    root().querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!;
  /** Limits use aria-disabled, so the button keeps focus (`disabledInteractive`). */
  const isDisabled = (b: HTMLButtonElement): boolean => b.getAttribute('aria-disabled') === 'true';
  const level = (): string => root().querySelector('.zoom-level')!.textContent!.trim();
  const loadAt = (naturalWidth: number): void => {
    Object.defineProperty(img(), 'naturalWidth', { value: naturalWidth, configurable: true });
    img().dispatchEvent(new Event('load'));
    fixture.detectChanges();
  };

  it('names the dialog and the image after the quote, in English and Arabic', () => {
    const name = enCatalog.quotations.review.preview.imageAlt.replace('{{name}}', 'IMG-20261203-WA0031.jpg');
    expect(root().querySelector('[mat-dialog-title]')!.textContent!.trim()).toBe(name);
    expect(img().getAttribute('alt')).toBe(name);
    expect(img().getAttribute('src')).toBe('https://storage.example.test/quote.jpg');

    translate.use('ar');
    fixture.detectChanges();
    const arName = arCatalog.quotations.review.preview.imageAlt.replace('{{name}}', 'IMG-20261203-WA0031.jpg');
    expect(img().getAttribute('alt')).toBe(arName);
    expect(button(arCatalog.quotations.review.preview.viewer.zoomIn)).not.toBeNull();
  });

  it('opens fitted to the window, with nothing smaller to zoom out to', () => {
    loadAt(1536);
    expect(img().classList).toContain('fit');
    expect(level()).toBe(viewer.fitLevel);
    expect(isDisabled(button(viewer.zoomOut))).toBeTrue();
    expect(isDisabled(button(viewer.fit))).toBeTrue();
    expect(isDisabled(button(viewer.zoomIn))).toBeFalse();
  });

  it('zooms in to actual size and beyond, out again, and back to fit', () => {
    loadAt(1536);
    button(viewer.zoomIn).click();
    fixture.detectChanges();
    expect(img().classList).not.toContain('fit');
    expect(img().style.inlineSize).toBe('1536px');
    expect(level()).toBe('100%');

    button(viewer.zoomIn).click();
    fixture.detectChanges();
    expect(img().style.inlineSize).toBe('2304px');
    expect(level()).toBe('150%');

    button(viewer.zoomOut).click();
    fixture.detectChanges();
    expect(level()).toBe('100%');

    button(viewer.fit).click();
    fixture.detectChanges();
    expect(img().classList).toContain('fit');
    expect(level()).toBe(viewer.fitLevel);
  });

  it('stops at the largest and smallest zoom', () => {
    loadAt(800);
    for (let i = 0; i < 10; i++) {
      button(viewer.zoomIn).click();
      fixture.detectChanges();
    }
    expect(level()).toBe('300%');
    expect(isDisabled(button(viewer.zoomIn))).toBeTrue();

    for (let i = 0; i < 10; i++) {
      button(viewer.zoomOut).click();
      fixture.detectChanges();
    }
    expect(level()).toBe('50%');
    expect(isDisabled(button(viewer.zoomOut))).toBeTrue();
  });

  it('keeps focus on a zoom button that reaches its limit, and ignores it there', () => {
    loadAt(800);
    button(viewer.zoomIn).click();
    fixture.detectChanges();
    const fit = button(viewer.fit);
    fit.focus();
    fit.click();
    fixture.detectChanges();
    expect(level()).toBe(viewer.fitLevel);
    expect(document.activeElement).toBe(fit);
    expect(fit.disabled).toBeFalse();

    fit.click();
    fixture.detectChanges();
    expect(level()).toBe(viewer.fitLevel);
  });

  it('lets the keyboard reach the scrollable image and close the dialog', () => {
    const stage = root().querySelector<HTMLElement>('.viewer-stage')!;
    expect(stage.getAttribute('tabindex')).toBe('0');
    expect(stage.getAttribute('aria-label')).toBe(viewer.stage);
    expect(root().querySelector('[role="toolbar"]')!.getAttribute('aria-label')).toBe(viewer.toolbar);
    button(viewer.close).click();
    expect(close).toHaveBeenCalled();
  });
});
