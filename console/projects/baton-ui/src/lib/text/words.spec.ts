import {count, firstName, listOf, ordinal, possessive} from './words';

describe('words', () => {
  it('takes the first name of a display name', () => {
    expect(firstName('Ana Ruiz')).toBe('Ana');
    expect(firstName('  Lea  Park ')).toBe('Lea');
  });

  it('writes the possessive with a typographic apostrophe', () => {
    expect(possessive('Ana Ruiz')).toBe('Ana Ruiz’s');
    expect(possessive('James')).toBe('James’');
  });

  it('writes queue positions as ordinals', () => {
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101].map(ordinal)).toEqual([
      '1st', '2nd', '3rd', '4th', '11th', '12th', '13th', '21st', '22nd', '23rd', '101st',
    ]);
  });

  it('counts with the right plural and thousands separators', () => {
    expect(count(1, 'claim')).toBe('1 claim');
    expect(count(0, 'claim')).toBe('0 claims');
    expect(count(1840, 'more')).toBe('1,840 mores');
    expect(count(2, 'person', 'people')).toBe('2 people');
  });

  it('joins names in a sentence', () => {
    expect(listOf([])).toBe('');
    expect(listOf(['Ana'])).toBe('Ana');
    expect(listOf(['Ana', 'Ben'])).toBe('Ana and Ben');
    expect(listOf(['Ben Okafor', 'Lea Park', 'Ana Ruiz'])).toBe('Ben Okafor, Lea Park and Ana Ruiz');
  });
});
