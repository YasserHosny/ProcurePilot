import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { type LandingShotId, type LandingShotView, injectLandingLocale, landingShot } from '../landing-shots';
import { RevealDirective } from '../reveal.directive';
import {
  ScreenshotDialogComponent,
  type ScreenshotDialogItem,
} from '../screenshot-dialog/screenshot-dialog.component';

export interface WorkflowStep {
  readonly id: string;
  readonly shot: LandingShotId;
  readonly numKey: string;
  readonly titleKey: string;
  readonly descriptionKey: string;
  readonly shotKey: string;
  readonly altKey: string;
}

export const WORKFLOW_STEPS: readonly WorkflowStep[] = [
  {
    id: 'quotes',
    shot: 'quote',
    numKey: 'landing.workflow.step1Num',
    titleKey: 'landing.workflow.step1Title',
    descriptionKey: 'landing.workflow.step1Description',
    shotKey: 'landing.workflow.step1Shot',
    altKey: 'landing.workflow.step1Alt',
  },
  {
    id: 'compare',
    shot: 'split',
    numKey: 'landing.workflow.step2Num',
    titleKey: 'landing.workflow.step2Title',
    descriptionKey: 'landing.workflow.step2Description',
    shotKey: 'landing.workflow.step2Shot',
    altKey: 'landing.workflow.step2Alt',
  },
  {
    id: 'approve',
    shot: 'approval',
    numKey: 'landing.workflow.step3Num',
    titleKey: 'landing.workflow.step3Title',
    descriptionKey: 'landing.workflow.step3Description',
    shotKey: 'landing.workflow.step3Shot',
    altKey: 'landing.workflow.step3Alt',
  },
  {
    id: 'verify',
    shot: 'ledger',
    numKey: 'landing.workflow.step4Num',
    titleKey: 'landing.workflow.step4Title',
    descriptionKey: 'landing.workflow.step4Description',
    shotKey: 'landing.workflow.step4Shot',
    altKey: 'landing.workflow.step4Alt',
  },
];

/**
 * "How it works": the four steps from a supplier's quote to a verified saving, each beside the
 * product screen that does it, captured in the language the page is shown in. A screen opens at
 * full size in the screenshot dialog.
 */
@Component({
  selector: 'app-landing-workflow',
  standalone: true,
  imports: [MatIconModule, RevealDirective, TranslatePipe],
  templateUrl: './landing-workflow.component.html',
  styleUrl: './landing-workflow.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LandingWorkflowComponent {
  private readonly translate = inject(TranslateService);
  private readonly dialog = inject(MatDialog);

  private readonly locale = injectLandingLocale();

  readonly steps = WORKFLOW_STEPS;
  /** Each step's screen for the current language, in step order. */
  readonly shots = computed<readonly LandingShotView[]>(() =>
    WORKFLOW_STEPS.map((step) => landingShot(step.shot, this.locale()))
  );

  /** Opens the step's screen at full size; the dialog steps through all four. */
  openShot(index: number): void {
    const shots = this.shots();
    const items: ScreenshotDialogItem[] = this.steps.map((step, stepIndex) => ({
      id: step.id,
      src: shots[stepIndex].src,
      alt: this.translate.instant(step.altKey),
      caption: this.translate.instant(step.shotKey),
    }));
    const safeIndex = index >= 0 && index < items.length ? index : 0;
    const active = items[safeIndex];

    this.dialog.open(ScreenshotDialogComponent, {
      data: {
        items,
        initialIndex: safeIndex,
        src: active.src,
        alt: active.alt,
        caption: active.caption,
      },
      restoreFocus: true,
      maxWidth: '95vw',
      panelClass: 'screenshot-dialog-panel',
    });
  }
}
