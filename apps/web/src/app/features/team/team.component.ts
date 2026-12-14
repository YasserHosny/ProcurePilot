import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnInit, inject, signal, ChangeDetectionStrategy } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatDividerModule } from '@angular/material/divider';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTableModule } from '@angular/material/table';
import { MatTabsModule } from '@angular/material/tabs';
import { MatTooltipModule } from '@angular/material/tooltip';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { ApiService } from '../../core/api/api.service';
import type { ApiError, Invitation, Member, Role } from '../../core/api/models';
import { RoleDirective } from '../../core/auth/role.directive';
import { SessionService } from '../../core/auth/session.service';
import { FormatDatePipe } from '../../core/format';
import { memberInitials } from '../../core/format/member-initials';
import { CursorPager } from '../../layout/list-pager/cursor-pager';
import { ListPagerComponent } from '../../layout/list-pager/list-pager.component';
import {
  ChangeRoleDialogComponent,
  type ChangeRoleDialogResult,
} from './change-role-dialog/change-role-dialog.component';
import { ConfirmDialogComponent } from './confirm-dialog/confirm-dialog.component';
import {
  EditNameDialogComponent,
  type EditNameDialogResult,
} from './edit-name-dialog/edit-name-dialog.component';
import { InviteDialogComponent } from './invite-dialog/invite-dialog.component';

@Component({
  selector: 'app-team',
  standalone: true,
  imports: [
    MatCardModule,
    MatTableModule,
    MatTabsModule,
    MatButtonModule,
    MatIconModule,
    MatMenuModule,
    MatChipsModule,
    MatDividerModule,
    MatTooltipModule,
    MatProgressSpinnerModule,
    MatSnackBarModule,
    MatDialogModule,
    TranslatePipe,
    FormatDatePipe,
    RoleDirective,
    ListPagerComponent,
  ],
  templateUrl: './team.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './team.component.scss',
})
export class TeamComponent implements OnInit {
  /** Avatar letters from the member's name, or from the email when they have none (PPS-296). */
  initials(member: Member): string {
    return memberInitials(member.display_name, member.email);
  }

  private readonly api = inject(ApiService);
  private readonly session = inject(SessionService);
  private readonly dialog = inject(MatDialog);
  private readonly snackBar = inject(MatSnackBar);
  private readonly translate = inject(TranslateService);

  readonly currentMember = this.session.currentMember;

  readonly isLoadingMembers = signal<boolean>(true);
  readonly isLoadingInvitations = signal<boolean>(true);
  readonly members = signal<Member[]>([]);
  readonly invitations = signal<Invitation[]>([]);
  readonly resendingIds = signal<ReadonlySet<string>>(new Set());
  readonly pager = new CursorPager('team');

  private memberRequestSeq = 0;

  readonly errorMessage = signal<string | null>(null);
  readonly errorTraceId = signal<string | null>(null);

  readonly memberColumns: readonly string[] = [
    'name',
    'email',
    'role',
    'status',
    'mfa',
    'joined',
    'actions',
  ];

  readonly invitationColumns: readonly string[] = [
    'email',
    'role',
    'status',
    'expires',
    'actions',
  ];

  ngOnInit(): void {
    this.loadMembers();
    this.loadInvitations();
  }

  loadMembers(): void {
    const seq = ++this.memberRequestSeq;
    this.isLoadingMembers.set(true);
    this.errorMessage.set(null);
    this.errorTraceId.set(null);

    const { cursor, limit } = this.pager.params();
    this.api.members(cursor, limit).subscribe({
      next: (res) => {
        if (seq !== this.memberRequestSeq) return;
        if (!this.pager.loaded(res)) {
          this.loadMembers();
          return;
        }
        this.members.set(res.items);
        this.isLoadingMembers.set(false);
      },
      error: (err: unknown) => {
        if (seq !== this.memberRequestSeq) return;
        if (!this.pager.failed()) this.members.set([]);
        this.isLoadingMembers.set(false);
        this.handleError(err);
      },
    });
  }

  loadInvitations(): void {
    this.isLoadingInvitations.set(true);
    this.api.invitations().subscribe({
      next: (res) => {
        this.invitations.set(res.items);
        this.isLoadingInvitations.set(false);
      },
      error: (err: unknown) => {
        this.isLoadingInvitations.set(false);
        this.handleError(err);
      },
    });
  }

  openInviteDialog(): void {
    const dialogRef = this.dialog.open(InviteDialogComponent, {
      width: '460px',
      disableClose: false,
    });

    dialogRef.afterClosed().subscribe((created) => {
      if (created) {
        this.loadInvitations();
        this.snackBar.open(this.translate.instant('team.inviteSuccess'), undefined, {
          duration: 3500,
        });
      }
    });
  }

  openEditNameDialog(member: Member): void {
    const dialogRef = this.dialog.open(EditNameDialogComponent, {
      width: '420px',
      data: { member },
    });

    dialogRef.afterClosed().subscribe((result: EditNameDialogResult | undefined) => {
      if (result && result.displayName !== (member.display_name ?? '')) {
        this.renameMember(member, result.displayName);
      }
    });
  }

  private renameMember(member: Member, newName: string): void {
    this.errorMessage.set(null);
    this.errorTraceId.set(null);

    this.api.renameMember(member.id, newName).subscribe({
      next: (updated) => {
        this.members.update((items) => items.map((m) => (m.id === updated.id ? updated : m)));
        this.snackBar.open(this.translate.instant('team.editNameSuccess'), undefined, {
          duration: 3500,
        });
      },
      error: (err: unknown) => {
        this.handleError(err);
      },
    });
  }

  openChangeRoleDialog(member: Member): void {
    const dialogRef = this.dialog.open(ChangeRoleDialogComponent, {
      width: '420px',
      data: { member },
    });

    dialogRef.afterClosed().subscribe((result: ChangeRoleDialogResult | undefined) => {
      if (result && result.role !== member.role) {
        this.changeRole(member, result.role, result.branchId);
      }
    });
  }

  /**
   * The role change and the branch assignment are two separate, sequential API calls — the
   * backend requires a membership to ALREADY hold branch_manager/approver before an assignment
   * can be created (FR-006), so the assignment can only be attempted AFTER the role change has
   * actually succeeded, never alongside or before it.
   */
  private changeRole(member: Member, newRole: Role, branchId: string | null): void {
    this.errorMessage.set(null);
    this.errorTraceId.set(null);

    this.api.changeMemberRole(member.id, newRole).subscribe({
      next: (updated) => {
        this.members.update((items) => items.map((m) => (m.id === updated.id ? updated : m)));
        this.snackBar.open(this.translate.instant('team.roleChangeSuccess'), undefined, {
          duration: 3500,
        });
        if (branchId) {
          this.assignBranch(updated.id, branchId);
        }
      },
      error: (err: unknown) => {
        this.handleError(err);
      },
    });
  }

  /**
   * Runs only after a successful role change (see changeRole). The role change is already
   * committed by this point, so a failure here is reported as its own, separate notification
   * rather than rolled into the role-change error state — the role DID change even if the
   * assignment didn't.
   */
  private assignBranch(membershipId: string, branchId: string): void {
    this.api.createBranchRoleAssignment({ membership_id: membershipId, branch_id: branchId }).subscribe({
      next: () => {
        this.snackBar.open(
          this.translate.instant('team.changeRoleDialog.branchAssignmentSuccess'),
          undefined,
          { duration: 3500 },
        );
      },
      error: (err: unknown) => {
        const message =
          err instanceof HttpErrorResponse && err.status === 409
            ? this.translate.instant('team.changeRoleDialog.duplicateAssignmentError')
            : this.translate.instant('team.changeRoleDialog.assignmentError');
        this.snackBar.open(message, undefined, { duration: 5000 });
      },
    });
  }

  openRemoveMemberDialog(member: Member): void {
    const dialogRef = this.dialog.open(ConfirmDialogComponent, {
      width: '440px',
      data: {
        titleKey: 'team.removeMemberDialog.title',
        messageKey: 'team.removeMemberDialog.message',
        email: member.email,
        confirmKey: 'team.removeMemberDialog.confirmButton',
        isDestructive: true,
      },
    });

    dialogRef.afterClosed().subscribe((confirmed: boolean | undefined) => {
      if (confirmed) {
        this.removeMember(member);
      }
    });
  }

  private removeMember(member: Member): void {
    this.errorMessage.set(null);
    this.errorTraceId.set(null);

    this.api.removeMember(member.id).subscribe({
      next: () => {
        // Refresh members list or mark status as removed
        this.loadMembers();
        this.snackBar.open(this.translate.instant('team.removeSuccess'), undefined, {
          duration: 3500,
        });
      },
      error: (err: unknown) => {
        this.handleError(err);
      },
    });
  }

  resendInvitation(invitation: Invitation): void {
    if (this.resendingIds().has(invitation.id)) {
      return;
    }
    this.resendingIds.update((ids) => {
      const next = new Set(ids);
      next.add(invitation.id);
      return next;
    });

    this.api.resendInvitation(invitation.id).subscribe({
      next: (result) => {
        this.resendingIds.update((ids) => {
          const next = new Set(ids);
          next.delete(invitation.id);
          return next;
        });
        this.dialog.open(InviteDialogComponent, { width: '460px', data: { result } });
        this.loadInvitations();
      },
      error: (err: unknown) => {
        this.resendingIds.update((ids) => {
          const next = new Set(ids);
          next.delete(invitation.id);
          return next;
        });
        const isResentRecently =
          err instanceof HttpErrorResponse &&
          err.status === 409 &&
          (err.error as ApiError | undefined)?.details?.['reason'] === 'resent_recently';

        const message = isResentRecently
          ? this.translate.instant('team.resendTooSoon')
          : this.translate.instant('team.genericError');

        this.snackBar.open(message, undefined, { duration: 5000 });
      },
    });
  }

  openRevokeInvitationDialog(invitation: Invitation): void {
    const dialogRef = this.dialog.open(ConfirmDialogComponent, {
      width: '440px',
      data: {
        titleKey: 'team.revokeInvitationDialog.title',
        messageKey: 'team.revokeInvitationDialog.message',
        email: invitation.email,
        confirmKey: 'team.revokeInvitationDialog.confirmButton',
        isDestructive: true,
      },
    });

    dialogRef.afterClosed().subscribe((confirmed: boolean | undefined) => {
      if (confirmed) {
        this.revokeInvitation(invitation);
      }
    });
  }

  private revokeInvitation(invitation: Invitation): void {
    this.errorMessage.set(null);
    this.errorTraceId.set(null);

    this.api.revokeInvitation(invitation.id).subscribe({
      next: () => {
        this.loadInvitations();
        this.snackBar.open(this.translate.instant('team.revokeSuccess'), undefined, {
          duration: 3500,
        });
      },
      error: (err: unknown) => {
        this.handleError(err);
      },
    });
  }

  private handleError(err: unknown): void {
    if (err instanceof HttpErrorResponse) {
      const apiError = err.error as ApiError | undefined;
      this.errorTraceId.set(apiError?.trace_id ?? null);

      // FR-012: Removing or demoting the last owner is refused by server with 409
      if (err.status === 409) {
        this.errorMessage.set(this.translate.instant('team.lastOwnerErrorMessage'));
        return;
      }

      this.errorMessage.set(
        apiError?.message ?? err.message ?? this.translate.instant('team.genericError'),
      );
      return;
    }

    this.errorMessage.set(this.translate.instant('team.genericError'));
  }
}
