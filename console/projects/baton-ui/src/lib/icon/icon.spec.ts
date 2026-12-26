import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Icon} from './icon';
import {ICON_TABLE, type IconTable} from './icon-table';
import {ICONS, IconName} from '../../brand/icons';

@Component({
  imports: [Icon],
  template: `<bt-icon [name]="name()" [size]="size()" />`,
})
class Host {
  readonly name = signal<IconName>('lock');
  readonly size = signal<16 | 20>(16);
}

describe('Icon', () => {
  it('draws the shapes of the brand icon it names, hidden from screen readers', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const svg: SVGSVGElement = fixture.nativeElement.querySelector('svg');
    expect(svg.getAttribute('aria-hidden')).toBe('true');
    expect(svg.getAttribute('viewBox')).toBe('0 0 24 24');
    const rect = svg.querySelector('rect');
    expect(rect?.getAttribute('width')).toBe('18');
    expect(svg.querySelector('path')?.getAttribute('d')).toBe('M7 11V7a5 5 0 0 1 10 0v4');
    expect(rect instanceof SVGRectElement).toBe(true);
  });

  it('redraws when the name changes and takes the requested size', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.name.set('users');
    fixture.componentInstance.size.set(20);
    await fixture.whenStable();
    const svg: SVGSVGElement = fixture.nativeElement.querySelector('svg');
    expect(svg.querySelectorAll('path').length).toBe(3);
    expect(svg.querySelector('circle')?.getAttribute('r')).toBe('4');
    expect(svg.querySelector('rect')).toBeNull();
    expect(svg.getBoundingClientRect().width).toBe(20);
  });

  it('draws lines with their end points, as the brand files have them', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.name.set('circle-alert');
    await fixture.whenStable();
    const lines = [...fixture.nativeElement.querySelectorAll('line')].map((line: SVGLineElement) => ['x1', 'x2', 'y1', 'y2'].map((name) => line.getAttribute(name)));
    expect(lines).toEqual([
      ['12', '12', '8', '12'],
      ['12', '12.01', '16', '16'],
    ]);
  });

  it('refuses to draw an empty square when a screen draws an icon before the icon table is registered', () => {
    TestBed.configureTestingModule({providers: [{provide: ICON_TABLE, useValue: signal<IconTable | null>(null)}]});
    const fixture = TestBed.createComponent(Host);
    expect(() => fixture.detectChanges()).toThrow('bt-icon lock drew before the icon table was registered');
  });

  it('gives every shape of every icon the attributes that place it', () => {
    const bare = Object.entries(ICONS).flatMap(([name, shapes]) => shapes.filter((shape) => Object.keys(shape).length === 1).map((shape) => `${name} ${shape.tag}`));
    expect(bare).toEqual([]);
  });
});
