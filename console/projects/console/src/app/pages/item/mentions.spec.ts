import {activeMention, insertMention, memberHandle, splitMentions} from './mentions';

describe('mentions', () => {
  it('derives a member handle from the display name, as the server resolves it', () => {
    expect(memberHandle('Ana Ruiz')).toBe('ana-ruiz');
    expect(memberHandle('  Ben  O’Kafor ')).toBe('ben-o-kafor');
    expect(memberHandle('Zoë Müller')).toBe('zoë-müller');
    expect(memberHandle('Payments')).toBe('payments');
  });

  it('turns resolved @handles into mentions and leaves unknown ones as text', () => {
    const parts = splitMentions('rounding differs for JPY, @ana-ruiz can you check? cc @payments and @nobody', [
      {member: {id: 'mbr_ana', display_name: 'Ana Ruiz'}},
      {team: 'Payments'},
    ]);
    expect(parts).toEqual([
      {kind: 'text', text: 'rounding differs for JPY, '},
      {kind: 'mention', name: 'Ana Ruiz'},
      {kind: 'text', text: ' can you check? cc '},
      {kind: 'mention', name: 'Payments'},
      {kind: 'text', text: ' and @nobody'},
    ]);
  });

  it('does not treat an email address as a mention', () => {
    expect(splitMentions('write to ana@ana-ruiz.example', [{member: {id: 'mbr_ana', display_name: 'Ana Ruiz'}}])).toEqual([
      {kind: 'text', text: 'write to ana@ana-ruiz.example'},
    ]);
  });

  it('finds the @word being typed before the caret', () => {
    expect(activeMention('Hello @an', 9)).toEqual({start: 6, query: 'an'});
    expect(activeMention('Hello @', 7)).toEqual({start: 6, query: ''});
    expect(activeMention('mail ana@x', 10)).toBeNull();
    expect(activeMention('Hello @ana done', 15)).toBeNull();
  });

  it('inserts the chosen handle in place of the typed query, with a space after it', () => {
    expect(insertMention('Hello @an, see this', {start: 6, query: 'an'}, 'ana-ruiz')).toEqual({text: 'Hello @ana-ruiz , see this', caret: 16});
  });
});
