import { Directive, ElementRef, OnDestroy, afterNextRender, inject } from '@angular/core';

/**
 * Reveals its host the first time it scrolls into view: adds `lp-reveal`, then `is-in` once at
 * least a slice of the element is on screen. The styles (landing.component.scss) keep the element
 * visible when the visitor prefers reduced motion, and the directive adds no class at all where
 * IntersectionObserver is missing, so content is never left hidden.
 */
@Directive({
  selector: '[appReveal]',
  standalone: true,
})
export class RevealDirective implements OnDestroy {
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private observer: IntersectionObserver | null = null;

  constructor() {
    afterNextRender(() => {
      if (typeof IntersectionObserver === 'undefined') {
        return;
      }
      const element = this.host.nativeElement;
      element.classList.add('lp-reveal');
      this.observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) {
            element.classList.add('is-in');
            this.disconnect();
          }
        },
        { rootMargin: '0px 0px -12% 0px' }
      );
      this.observer.observe(element);
    });
  }

  ngOnDestroy(): void {
    this.disconnect();
  }

  private disconnect(): void {
    this.observer?.disconnect();
    this.observer = null;
  }
}
