import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnInit, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatRadioModule } from '@angular/material/radio';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ApiService } from '../../../core/api/api.service';
import type { ApiError } from '../../../core/api/models';
import { SessionService } from '../../../core/auth/session.service';

interface ErrorAlert {
  readonly title: string;
  readonly message: string;
  readonly traceId?: string;
}

@Component({
  selector: 'app-accept-invitation',
  standalone: true,
  imports: [
    ReactiveFormsModule,
    RouterLink,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatRadioModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule,
    TranslatePipe,
  ],
  templateUrl: './accept-invitation.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './accept-invitation.component.scss',
})
export class AcceptInvitationComponent implements OnInit {
  private readonly fb = inject(FormBuilder);
  private readonly api = inject(ApiService);
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly translate = inject(TranslateService);

  readonly isSubmitting = signal<boolean>(false);
  readonly hidePassword = signal<boolean>(true);
  readonly errorAlert = signal<ErrorAlert | null>(null);
  /** The address the invitation was sent to, so an existing account knows which password to enter. */
  readonly invitedEmail = signal<string | null>(null);

  /**
   * 'new' = sets a password (at least 12 characters); 'existing' = signs in with the account's
   * current password. The API needs a password in both cases to issue the session.
   */
  readonly accountMode = signal<'new' | 'existing'>('new');

  readonly form = this.fb.nonNullable.group({
    token: ['', [Validators.required]],
    password: ['', [Validators.required, Validators.minLength(12)]],
  });

  ngOnInit(): void {
    const tokenParam =
      this.route.snapshot.queryParamMap.get('token') ??
      this.route.snapshot.queryParamMap.get('invitation_token');
    if (tokenParam) {
      this.form.patchValue({ token: tokenParam.trim() });
      this.loadInvitedEmail(tokenParam.trim());
    }
  }

  /** Looks up the invited address; a refused token shows the same alert accepting would. */
  loadInvitedEmail(token: string): void {
    this.invitedEmail.set(null);
    if (!token) return;
    this.api.previewInvitation(token).subscribe({
      next: ({ email }) => this.invitedEmail.set(email),
      error: (err: unknown) => {
        if (err instanceof HttpErrorResponse && err.status === 403) {
          this.errorAlert.set({
            title: this.translate.instant('onboarding.acceptInvitation.invalidOrExpiredTitle'),
            message: this.translate.instant('onboarding.acceptInvitation.invalidOrExpiredMessage'),
            traceId: (err.error as ApiError | undefined)?.trace_id,
          });
        }
      },
    });
  }

  onAccountModeChange(mode: 'new' | 'existing'): void {
    this.accountMode.set(mode);
    const passwordControl = this.form.controls.password;

    passwordControl.setValue('');
    passwordControl.setValidators(
      mode === 'new' ? [Validators.required, Validators.minLength(12)] : [Validators.required],
    );
    passwordControl.markAsUntouched();
    passwordControl.updateValueAndValidity();
  }

  togglePasswordVisibility(): void {
    this.hidePassword.update((v) => !v);
  }

  onSubmit(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }

    this.errorAlert.set(null);
    this.isSubmitting.set(true);

    const { token, password } = this.form.getRawValue();
    this.api.acceptInvitation(token.trim(), password).subscribe({
      next: (session) => {
        // Still submitting until the session is stored, so a second click sends nothing.
        this.session.signIn(session).subscribe({
          next: () => {
            this.isSubmitting.set(false);
            void this.router.navigate(['/home']);
          },
          // The invitation was accepted, but this browser couldn't keep the sign-in: say so.
          error: () => {
            this.isSubmitting.set(false);
            this.errorAlert.set({
              title: this.translate.instant('onboarding.acceptInvitation.defaultErrorTitle'),
              message: this.translate.instant('onboarding.acceptInvitation.sessionNotStored'),
            });
          },
        });
      },
      error: (err: unknown) => {
        this.isSubmitting.set(false);
        if (err instanceof HttpErrorResponse) {
          const apiError = err.error as ApiError | undefined;
          if (err.status === 403) {
            this.errorAlert.set({
              title: this.translate.instant('onboarding.acceptInvitation.invalidOrExpiredTitle'),
              message: this.translate.instant(
                'onboarding.acceptInvitation.invalidOrExpiredMessage',
              ),
              traceId: apiError?.trace_id,
            });
            return;
          }

          this.errorAlert.set({
            title: this.translate.instant('onboarding.acceptInvitation.defaultErrorTitle'),
            message:
              apiError?.message ??
              err.message ??
              this.translate.instant('onboarding.acceptInvitation.genericError'),
            traceId: apiError?.trace_id,
          });
          return;
        }

        this.errorAlert.set({
          title: this.translate.instant('onboarding.acceptInvitation.defaultErrorTitle'),
          message: this.translate.instant('onboarding.acceptInvitation.genericError'),
        });
      },
    });
  }
}
