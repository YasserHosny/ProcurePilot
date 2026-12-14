import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, Router, provideRouter } from '@angular/router';
import { TranslateService, provideTranslateService } from '@ngx-translate/core';
import { Subject, of, throwError } from 'rxjs';

import enCatalog from '../../../../../../../packages/i18n/en.json';
import { ApiService } from '../../../core/api/api.service';
import type { Session } from '../../../core/api/models';
import { SessionService } from '../../../core/auth/session.service';
import { AcceptInvitationComponent } from './accept-invitation.component';

describe('AcceptInvitationComponent (T059)', () => {
  let component: AcceptInvitationComponent;
  let fixture: ComponentFixture<AcceptInvitationComponent>;
  let apiService: jasmine.SpyObj<ApiService>;
  let sessionService: jasmine.SpyObj<SessionService>;
  let router: Router;

  beforeEach(async () => {
    apiService = jasmine.createSpyObj('ApiService', ['acceptInvitation', 'previewInvitation']);
    apiService.previewInvitation.and.returnValue(of({ email: 'colleague@example.com' }));
    sessionService = jasmine.createSpyObj('SessionService', ['signIn']);
    sessionService.signIn.and.callFake((session: Session) => of(session));

    await TestBed.configureTestingModule({
      imports: [AcceptInvitationComponent],
      providers: [
        provideTranslateService(),
        provideRouter([]),
        { provide: ApiService, useValue: apiService },
        { provide: SessionService, useValue: sessionService },
        {
          provide: ActivatedRoute,
          useValue: {
            snapshot: {
              queryParamMap: {
                get: (key: string) => (key === 'token' ? 'token_abc12345678901234567890' : null),
              },
            },
          },
        },
      ],
    }).compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate');

    const translate = TestBed.inject(TranslateService);
    translate.setTranslation('en', enCatalog);
    translate.use('en');

    fixture = TestBed.createComponent(AcceptInvitationComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should initialize token from route query params', () => {
    expect(component.form.controls.token.value).toBe('token_abc12345678901234567890');
  });

  it('shows the address the invitation was sent to', () => {
    expect(apiService.previewInvitation).toHaveBeenCalledWith('token_abc12345678901234567890');
    const line = fixture.debugElement.query(By.css('[data-testid="accept-invitation-email"]'));
    expect(line).toBeTruthy();
    expect(line.nativeElement.textContent).toContain('colleague@example.com');
    expect(line.nativeElement.textContent).toContain('Invitation for:');
  });

  it('shows the refused alert when the preview is refused', () => {
    apiService.previewInvitation.and.returnValue(
      throwError(() => new HttpErrorResponse({ status: 403, error: { trace_id: 'tr_prev' } })),
    );
    component.loadInvitedEmail('token_abc12345678901234567890');
    fixture.detectChanges();

    expect(component.invitedEmail()).toBeNull();
    expect(component.errorAlert()?.title).toBe('Invitation Refused');
    expect(component.errorAlert()?.traceId).toBe('tr_prev');
  });

  it('does not look up an empty token', () => {
    apiService.previewInvitation.calls.reset();
    component.loadInvitedEmail('');
    expect(apiService.previewInvitation).not.toHaveBeenCalled();
  });

  it('renders legal signup notice with links to terms and privacy when accountMode is new', () => {
    component.onAccountModeChange('new');
    fixture.detectChanges();
    const notice = fixture.debugElement.query(By.css('.accept-legal-notice'));
    expect(notice).toBeTruthy();
    const termsLink = notice.query(By.css('a[routerLink="/terms"]'));
    expect(termsLink).toBeTruthy();
    expect(termsLink.nativeElement.textContent.trim()).toBe('Terms of Service');
    const privacyLink = notice.query(By.css('a[routerLink="/privacy"]'));
    expect(privacyLink).toBeTruthy();
    expect(privacyLink.nativeElement.textContent.trim()).toBe('Privacy Policy');
  });

  it('requires a 12-character password for a new account and the current password for an existing one', () => {
    const password = component.form.controls.password;
    expect(component.accountMode()).toBe('new');
    password.setValue('short');
    expect(password.hasError('minlength')).toBeTrue();

    component.onAccountModeChange('existing');
    expect(component.accountMode()).toBe('existing');
    expect(password.value).toBe('');
    expect(password.hasError('required')).toBeTrue();
    password.setValue('short');
    expect(password.valid).toBeTrue();
  });

  it('shows the current-password field for an existing account', () => {
    component.onAccountModeChange('existing');
    fixture.detectChanges();
    const input = fixture.debugElement.query(By.css('[data-testid="accept-invitation-password"]'));
    expect(input).toBeTruthy();
    expect(input.nativeElement.getAttribute('autocomplete')).toBe('current-password');
  });

  it('sends the current password when an existing account accepts', () => {
    apiService.acceptInvitation.and.returnValue(throwError(() => new HttpErrorResponse({ status: 401 })));
    component.onAccountModeChange('existing');
    component.form.controls.password.setValue('ExistingPassword1!');
    component.onSubmit();

    expect(apiService.acceptInvitation).toHaveBeenCalledWith(
      'token_abc12345678901234567890',
      'ExistingPassword1!',
    );
  });

  it('should call api.acceptInvitation, store the session and navigate on success', () => {
    const mockSession: Session = {
      access_token: 'acc_123',
      refresh_token: 'ref_123',
      expires_in: 3600,
      user: {
        id: 'u_123',
        email: 'colleague@example.com',
        role: 'buyer',
        preferred_locale: 'en',
        mfa_enabled: false,
        tenant: {
          id: 't_123',
          name: 'Acme',
          slug: 'acme',
          region: 'GB',
          currency: 'GBP',
          tax_model: 'uk_vat_standard',
          default_locale: 'en',
          created_at: '2026-08-20T10:00:00Z',
        },
      },
    };

    apiService.acceptInvitation.and.returnValue(of(mockSession));

    component.form.controls.password.setValue('SuperSecretPassword123!');
    component.onSubmit();

    expect(apiService.acceptInvitation).toHaveBeenCalledWith(
      'token_abc12345678901234567890',
      'SuperSecretPassword123!',
    );
    expect(sessionService.signIn).toHaveBeenCalledWith(mockSession);
    expect(router.navigate).toHaveBeenCalledWith(['/home']);
  });

  it('says so, and lets the person try again, when the session can\'t be stored', () => {
    sessionService.signIn.and.returnValue(throwError(() => new Error('QuotaExceededError')));
    apiService.acceptInvitation.and.returnValue(of({} as Session));
    component.form.controls.password.setValue('SuperSecretPassword123!');

    component.onSubmit();

    expect(component.isSubmitting()).toBeFalse();
    expect(component.errorAlert()).not.toBeNull();
    expect(router.navigate).not.toHaveBeenCalled();
  });

  it('stays submitting until the session is stored, so a second click sends nothing', () => {
    const stored = new Subject<Session>();
    sessionService.signIn.and.returnValue(stored);
    apiService.acceptInvitation.and.returnValue(of({} as Session));
    component.form.controls.password.setValue('SuperSecretPassword123!');

    component.onSubmit();

    expect(component.isSubmitting()).toBeTrue();
    expect(router.navigate).not.toHaveBeenCalled();
    stored.next({} as Session);
    expect(router.navigate).toHaveBeenCalledWith(['/home']);
  });

  it('should display error alert when invitation is 403 (invalid, expired or revoked)', () => {
    const error403 = new HttpErrorResponse({
      status: 403,
      error: {
        code: 'invalid_invitation',
        message: 'Token expired',
        trace_id: 'tr_403',
      },
    });

    apiService.acceptInvitation.and.returnValue(throwError(() => error403));

    component.form.controls.password.setValue('SuperSecretPassword123!');
    component.onSubmit();

    expect(component.errorAlert()?.title).toContain('Invitation Refused');
    expect(component.errorAlert()?.traceId).toBe('tr_403');
  });
});
