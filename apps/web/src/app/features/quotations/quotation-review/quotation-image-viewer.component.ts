import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import type { SafeResourceUrl } from '@angular/platform-browser';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';

import { FormatService } from '../../../core/format/format.service';

export interface QuotationImageViewerData {
  readonly src: SafeResourceUrl;
  readonly name: string;
}

/** Zoom steps as a share of the photo's natural width; `null` is «fit to the window». */
const ZOOM_LEVELS = [0.5, 0.75, 1, 1.5, 2, 3] as const;

/**
 * A photo quote at full size (PPS-264). The review panel fits the photo to 600 px, too small for its
 * line items; this dialog shows it fitted or at natural size and beyond, in a scrollable stage.
 */
@Component({
  selector: 'app-quotation-image-viewer',
  standalone: true,
  imports: [MatButtonModule, MatDialogModule, MatIconModule, MatTooltipModule, TranslatePipe],
  templateUrl: './quotation-image-viewer.component.html',
  styleUrl: './quotation-image-viewer.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class QuotationImageViewerComponent {
  readonly data: QuotationImageViewerData = inject(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(MatDialogRef<QuotationImageViewerComponent>);
  private readonly translate = inject(TranslateService);
  private readonly format = inject(FormatService);

  readonly zoom = signal<number | null>(null);
  readonly naturalWidth = signal(0);
  readonly canZoomIn = computed(() => this.zoom() !== ZOOM_LEVELS[ZOOM_LEVELS.length - 1]);
  readonly canZoomOut = computed(() => {
    const zoom = this.zoom();
    return zoom !== null && zoom !== ZOOM_LEVELS[0];
  });
  readonly widthPx = computed(() => {
    const zoom = this.zoom();
    return zoom === null || !this.naturalWidth() ? null : Math.round(this.naturalWidth() * zoom);
  });

  zoomLabel(): string {
    const zoom = this.zoom();
    return zoom === null
      ? this.translate.instant('quotations.review.preview.viewer.fitLevel')
      : this.translate.instant('quotations.review.preview.viewer.zoomLevel', {
          percent: this.format.formatNumber(zoom * 100),
        });
  }

  onLoad(img: HTMLImageElement): void {
    this.naturalWidth.set(img.naturalWidth);
  }

  /** From «fit», zooming in shows the photo at its natural size. */
  zoomIn(): void {
    const zoom = this.zoom();
    if (zoom === null) {
      this.zoom.set(1);
      return;
    }
    const next = ZOOM_LEVELS.find((level) => level > zoom);
    if (next !== undefined) this.zoom.set(next);
  }

  zoomOut(): void {
    const zoom = this.zoom();
    if (zoom === null) return;
    const previous = [...ZOOM_LEVELS].reverse().find((level) => level < zoom);
    if (previous !== undefined) this.zoom.set(previous);
  }

  fit(): void {
    this.zoom.set(null);
  }

  close(): void {
    this.dialogRef.close();
  }
}
