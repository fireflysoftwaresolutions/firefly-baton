import {Component, computed, input} from '@angular/core';
import {ICONS, IconName, IconShape} from '../../brand/icons';

/**
 * One icon of the brand set (Lucide, 24 by 24, 2 px stroke in currentColor), drawn from data so it needs no
 * innerHTML and no external sprite. Always decorative: the text next to it carries the meaning.
 */
@Component({
  selector: 'bt-icon',
  template: `
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
      focusable="false"
      [attr.width]="size()"
      [attr.height]="size()"
    >
      @for (shape of shapes(); track $index) {
        @switch (shape.tag) {
          @case ('path') {
            <svg:path [attr.d]="shape['d']" />
          }
          @case ('circle') {
            <svg:circle [attr.cx]="shape['cx']" [attr.cy]="shape['cy']" [attr.r]="shape['r']" />
          }
          @case ('ellipse') {
            <svg:ellipse [attr.cx]="shape['cx']" [attr.cy]="shape['cy']" [attr.rx]="shape['rx']" [attr.ry]="shape['ry']" />
          }
          @case ('rect') {
            <svg:rect
              [attr.x]="shape['x']"
              [attr.y]="shape['y']"
              [attr.width]="shape['width']"
              [attr.height]="shape['height']"
              [attr.rx]="shape['rx']"
              [attr.ry]="shape['ry']"
            />
          }
          @case ('line') {
            <svg:line [attr.x1]="shape['x1']" [attr.y1]="shape['y1']" [attr.x2]="shape['x2']" [attr.y2]="shape['y2']" />
          }
          @case ('polyline') {
            <svg:polyline [attr.points]="shape['points']" />
          }
          @case ('polygon') {
            <svg:polygon [attr.points]="shape['points']" />
          }
        }
      }
    </svg>
  `,
  styles: `
    :host {
      display: inline-flex;
      flex: none;
      line-height: 0;
      vertical-align: -3px;
    }
    svg {
      display: block;
    }
  `,
})
export class Icon {
  readonly name = input.required<IconName>();
  readonly size = input<10 | 12 | 14 | 16 | 20 | 24 | 28>(16);
  protected readonly shapes = computed<readonly IconShape[]>(() => ICONS[this.name()]);
}
