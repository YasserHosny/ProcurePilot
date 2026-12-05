import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnInit, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSelectModule } from '@angular/material/select';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ApiService } from '../../../core/api/api.service';
import type { ApiError, ConfigOptions } from '../../../core/api/models';
import { SessionService } from '../../../core/auth/session.service';
import { I18nService } from '../../../core/i18n';
import { BrandLogoComponent } from '../../../layout/brand-logo/brand-logo.component';

interface ErrorAlert {
  readonly type: 'error' | 'forbidden';
  readonly title: string;
  readonly message: string;
  readonly traceId?: string;
}

@Component({
  selector: 'app-signup',
  standalone: true,
  imports: [
    BrandLogoComponent,
    ReactiveFormsModule,
    RouterLink,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule,
    TranslatePipe,
  ],
  templateUrl: './signup.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './signup.component.scss',
})
export class SignupComponent implements OnInit {
  private readonly fb = inject(FormBuilder);
  private readonly api = inject(ApiService);
  private readonly session = inject(SessionService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  private readonly translate = inject(TranslateService);
  readonly i18n = inject(I18nService);

  readonly isSubmitting = signal<boolean>(false);
  readonly isLoadingConfig = signal<boolean>(true);
  readonly hidePassword = signal<boolean>(true);
  readonly configOptions = signal<ConfigOptions | null>(null);
  readonly errorAlert = signal<ErrorAlert | null>(null);

  /**
   * Reactive form for workspace creation (FR-031).
   * Note: Region, currency, and tax_model deliberately have NO pre-selected default value.
   */
  readonly form = this.fb.nonNullable.group({
    invitation_token: ['', [Validators.required, Validators.minLength(32)]],
    business_name: ['', [Validators.required, Validators.maxLength(200)]],
    display_name: [
      '',
      [
        Validators.required,
        Validators.maxLength(100),
        (control: { value: unknown }) =>
          typeof control.value === 'string' && control.value.trim().length === 0
            ? { whitespace: true }
            : null,
      ],
    ],
    email: ['', [Validators.required, Validators.email]],
    password: ['', [Validators.required, Validators.minLength(12)]],
    region: ['', [Validators.required]],
    currency: ['', [Validators.required]],
    tax_model: ['', [Validators.required]],
  });

  ngOnInit(): void {
    const tokenParam =
      this.route.snapshot.queryParamMap.get('token') ??
      this.route.snapshot.queryParamMap.get('invitation_token');
    if (tokenParam) {
      this.form.patchValue({ invitation_token: tokenParam });
    }

    this.loadConfigOptions();
  }

  loadConfigOptions(): void {
    this.isLoadingConfig.set(true);
    this.api.configOptions().subscribe({
      next: (options) => {
        this.configOptions.set(options);
        this.isLoadingConfig.set(false);
      },
      error: () => {
        this.isLoadingConfig.set(false);
        this.errorAlert.set({
          type: 'error',
          title: this.translate.instant('onboarding.signup.defaultErrorTitle'),
          message: this.translate.instant('onboarding.signup.configError'),
        });
      },
    });
  }

  togglePasswordVisibility(): void {
    this.hidePassword.update((val) => !val);
  }

  onSubmit(): void {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }

    this.errorAlert.set(null);
    this.isSubmitting.set(true);

    const formVal = this.form.getRawValue();

    this.api
      .signup({
        invitation_token: formVal.invitation_token.trim(),
        business_name: formVal.business_name.trim(),
        display_name: formVal.display_name.trim(),
        email: formVal.email.trim(),
        password: formVal.password,
        region: formVal.region,
        currency: formVal.currency,
        tax_model: formVal.tax_model,
        default_locale: this.i18n.currentLocale(),
      })
      .subscribe({
        next: (session) => {
          // Still submitting until the session is stored, so a second click sends nothing.
          this.session.signIn(session).subscribe({
            next: () => {
              this.isSubmitting.set(false);
              void this.router.navigate(['/onboarding/plan']);
            },
            // The account exists, but this browser couldn't keep the sign-in: say so.
            error: () => {
              this.isSubmitting.set(false);
              this.errorAlert.set({
                type: 'error',
                title: this.translate.instant('onboarding.signup.defaultErrorTitle'),
                message: this.translate.instant('onboarding.signup.sessionNotStored'),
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
                type: 'forbidden',
                title: this.translate.instant('onboarding.signup.invitationForbiddenTitle'),
                message: this.translate.instant('onboarding.signup.invitationForbiddenMessage'),
                traceId: apiError?.trace_id,
              });
              return;
            }

            this.errorAlert.set({
              type: 'error',
              title: this.translate.instant('onboarding.signup.defaultErrorTitle'),
              message:
                apiError?.message ??
                err.message ??
                this.translate.instant('onboarding.signup.invitationForbiddenMessage'),
              traceId: apiError?.trace_id,
            });
            return;
          }

          this.errorAlert.set({
            type: 'error',
            title: this.translate.instant('onboarding.signup.defaultErrorTitle'),
            message: this.translate.instant('onboarding.signup.configError'),
          });
        },
      });
  }
}
