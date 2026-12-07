import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { provideTranslateService } from '@ngx-translate/core';

import { AppComponent } from './app.component';
import { CHUNK_LOAD_PAGE_RELOAD, ChunkLoadRecoveryState } from './core/routing/chunk-load-recovery';

describe('AppComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AppComponent],
      providers: [
        provideRouter([]),
        provideHttpClient(withXhr()),
        provideHttpClientTesting(),
        provideTranslateService({ fallbackLang: 'en' }),
      ],
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(AppComponent);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it('says the new version could not load, with a Reload button, once recovery gives up (PPS-301)', () => {
    const reload = jasmine.createSpy('reload');
    TestBed.overrideProvider(CHUNK_LOAD_PAGE_RELOAD, { useValue: reload });
    const fixture = TestBed.createComponent(AppComponent);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('[data-testid="chunk-load-failed"]')).toBeNull();

    TestBed.inject(ChunkLoadRecoveryState).failed.set(true);
    fixture.detectChanges();
    const notice = element.querySelector('[data-testid="chunk-load-failed"]');
    expect(notice?.getAttribute('role')).toBe('alert');
    expect(notice?.textContent).toContain('common.chunkLoadFailed.message');
    (notice?.querySelector('button') as HTMLButtonElement).click();
    expect(reload).toHaveBeenCalledWith(location.pathname + location.search);
  });
});
