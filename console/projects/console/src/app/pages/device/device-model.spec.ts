import {normalizeCode, platformWords, spokenCode} from './device-model';

describe('device approval model', () => {
  it('reads the code case-insensitively with the hyphen optional', () => {
    expect(normalizeCode('wdjbmjht')).toBe('WDJB-MJHT');
    expect(normalizeCode(' WDJB-MJHT ')).toBe('WDJB-MJHT');
    expect(normalizeCode('wdj-bmjht')).toBe('WDJB-MJHT');
    expect(normalizeCode('WDJB-MJH')).toBeNull();
  });

  it('spells the code for screen readers', () => {
    expect(spokenCode('WDJB-MJHT')).toBe('W D J B, M J H T');
  });

  it('names the platform as people know it', () => {
    expect(platformWords('macos 15 on arm64')).toBe('macOS 15 on arm64');
    expect(platformWords('Windows 11')).toBe('Windows 11');
  });
});
