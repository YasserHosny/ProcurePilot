import { TranslateService } from '@ngx-translate/core';

import { FormatService } from '../../core/format/format.service';

/**
 * «Basmati rice 10 kg +3 more»: an RFQ's first product and how many more lines it has (PPS-248).
 * The product name is isolated (U+2068…U+2069) so an Arabic or English name keeps its own
 * direction inside the other language's sentence. Empty when the RFQ names no product.
 */
export function rfqItemsLabel(
  firstItem: string | null | undefined,
  itemCount: number,
  translate: TranslateService,
  format: FormatService,
): string {
  if (!firstItem) return '';
  const item = `⁨${firstItem}⁩`;
  const more = itemCount - 1;
  return more > 0
    ? translate.instant('rfq.history.itemsMore', { item, count: format.formatNumber(more) })
    : item;
}
