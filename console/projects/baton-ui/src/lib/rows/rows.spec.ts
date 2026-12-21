import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations} from '../../../testing';
import {Rows} from './rows';

@Component({
  imports: [Rows],
  template: `
    <div btRows style="--cols: minmax(0, 1fr) 6rem">
      <section class="card list">
        <div class="row-list lined">
          <div class="row-item"><a class="row-link" href="#pricing">Pricing</a><span class="cell end">10:41</span></div>
          <div class="row-item"><a class="row-link" href="#orders">sales.orders</a><span class="cell end">10:40</span></div>
        </div>
      </section>
      <section class="card list">
        <div class="row-list lined">
          <div class="row-item"><button class="row-link" type="button">EU fee benchmarks</button><span class="cell end">09:20</span></div>
        </div>
      </section>
    </div>
  `,
})
class Host {}

function press(key: string): void {
  document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}));
}

describe('Rows', () => {
  it('moves between rows with the arrow keys, across cards', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const links = [...fixture.nativeElement.querySelectorAll('.row-link')] as HTMLElement[];
    links[0].focus();
    press('ArrowDown');
    expect(document.activeElement).toBe(links[1]);
    press('ArrowDown');
    expect(document.activeElement).toBe(links[2]);
    press('ArrowDown');
    expect(document.activeElement).toBe(links[2]);
    press('ArrowUp');
    expect(document.activeElement).toBe(links[1]);
  });

  it('jumps to the first and last row with Home and End', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const links = [...fixture.nativeElement.querySelectorAll('.row-link')] as HTMLElement[];
    links[1].focus();
    press('End');
    expect(document.activeElement).toBe(links[2]);
    press('Home');
    expect(document.activeElement).toBe(links[0]);
  });

  it('makes the whole row one target, and passes axe', async () => {
    const fixture = TestBed.createComponent(Host);
    await fixture.whenStable();
    const row = fixture.nativeElement.querySelector('.row-item') as HTMLElement;
    const link = row.querySelector('.row-link') as HTMLElement;
    const box = row.getBoundingClientRect();
    expect(document.elementFromPoint(box.right - 2, box.top + box.height / 2)).toBe(link);
    await expectNoAxeViolations(fixture.nativeElement);
  });
});
