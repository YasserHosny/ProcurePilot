import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { By } from '@angular/platform-browser';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';

import arCatalog from '../../../../../../../packages/i18n/ar.json';
import enCatalog from '../../../../../../../packages/i18n/en.json';
import { LANDING_SHOTS } from '../landing-shots';
import { ScreenshotDialogComponent } from '../screenshot-dialog/screenshot-dialog.component';
import { LandingWorkflowComponent, WORKFLOW_STEPS } from './landing-workflow.component';

describe('LandingWorkflowComponent', () => {
  let component: LandingWorkflowComponent;
  let fixture: ComponentFixture<LandingWorkflowComponent>;
  let translate: TranslateService;
  let dialogSpy: jasmine.SpyObj<MatDialog>;

  beforeEach(async () => {
    dialogSpy = jasmine.createSpyObj('MatDialog', ['open']);
    dialogSpy.open.and.returnValue({} as MatDialogRef<unknown, unknown>);

    await TestBed.configureTestingModule({
      imports: [LandingWorkflowComponent],
      providers: [provideTranslateService(), { provide: MatDialog, useValue: dialogSpy }],
    }).compileComponents();

    translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog);
    translate.setTranslation('ar', arCatalog);
    translate.use('en');

    fixture = TestBed.createComponent(LandingWorkflowComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('creates the component', () => {
    expect(component).toBeTruthy();
  });

  it('heads the section and anchors it for the navigation', () => {
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('section#how')?.getAttribute('aria-labelledby')).toBe('workflow-heading');
    expect(el.querySelector('.workflow-label')?.textContent?.trim()).toBe('How it works');
    expect(el.querySelector('#workflow-heading')?.textContent?.trim()).toBe(
      "From a supplier's quote to a verified saving"
    );
    expect(el.querySelector('.workflow-fine')?.textContent).toContain('made up for this demonstration');
  });

  it('renders the four steps in order as a list, each with a sized screen and a demonstration caption', () => {
    const steps = fixture.debugElement.queryAll(By.css('ol.workflow-sequence > li.workflow-step'));
    expect(steps.length).toBe(4);

    steps.forEach((step, i) => {
      const shot = LANDING_SHOTS.en[WORKFLOW_STEPS[i].shot];
      expect(step.query(By.css('.workflow-step-num')).nativeElement.textContent.trim()).toBe(`Step 0${i + 1}`);
      const img = step.query(By.css('img')).nativeElement as HTMLImageElement;
      expect(img.getAttribute('src')).toBe(`/landing/real/en/${shot.file}`);
      expect(img.getAttribute('width')).toBe(String(shot.width));
      expect(img.getAttribute('height')).toBe(String(shot.height));
      expect(img.getAttribute('loading')).toBe('lazy');
      expect(step.query(By.css('figcaption')).nativeElement.textContent).toContain('Demonstration data');
    });
  });

  it('opens the clicked screen in the dialog with all four to step through', () => {
    const buttons = fixture.debugElement.queryAll(By.css('.shot-enlarge-btn'));
    expect(buttons.length).toBe(4);
    for (const button of buttons) {
      expect(button.nativeElement.getAttribute('type')).toBe('button');
      expect(button.nativeElement.getAttribute('aria-label')).toMatch(/^Enlarge screenshot: .+ · Demonstration data$/);
    }

    buttons[3].nativeElement.click();

    expect(dialogSpy.open).toHaveBeenCalledOnceWith(
      ScreenshotDialogComponent,
      jasmine.objectContaining({
        data: jasmine.objectContaining({
          initialIndex: 3,
          src: '/landing/real/en/step-ledger.webp',
          caption: 'Savings ledger · Demonstration data',
        }),
        restoreFocus: true,
      })
    );
    const data = dialogSpy.open.calls.mostRecent().args[1]?.data as { items: { id: string }[] };
    expect(data.items.map((item) => item.id)).toEqual(['quotes', 'compare', 'approve', 'verify']);
  });

  it('falls back to the first screen for an index outside the steps', () => {
    component.openShot(9);
    expect(dialogSpy.open).toHaveBeenCalledWith(
      ScreenshotDialogComponent,
      jasmine.objectContaining({ data: jasmine.objectContaining({ initialIndex: 0 }) })
    );
  });

  it('translates the captions and the dialog items to Arabic, and shows the Arabic captures', () => {
    translate.use('ar');
    fixture.detectChanges();

    const captions = fixture.debugElement
      .queryAll(By.css('figcaption'))
      .map((caption) => caption.nativeElement.textContent.trim());
    expect(captions).toEqual([
      'مراجعة عرض السعر · بيانات توضيحية',
      'تقسيم السلة · بيانات توضيحية',
      'طلب الشراء · بيانات توضيحية',
      'سجل التوفيرات · بيانات توضيحية',
    ]);

    const images = fixture.debugElement.queryAll(By.css('.step-shot-image'));
    images.forEach((image, i) => {
      const shot = LANDING_SHOTS.ar[WORKFLOW_STEPS[i].shot];
      expect(image.nativeElement.getAttribute('src')).toBe(`/landing/real/ar/${shot.file}`);
      expect(image.nativeElement.getAttribute('height')).toBe(String(shot.height));
    });

    component.openShot(1);
    const data = dialogSpy.open.calls.mostRecent().args[1]?.data as { caption: string; alt: string; src: string };
    expect(data.src).toBe('/landing/real/ar/step-split.webp');
    expect(data.caption).toBe('تقسيم السلة · بيانات توضيحية');
    expect(data.alt).toContain('بيانات توضيحية');
  });
});
