import {provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {Router, TitleStrategy} from '@angular/router';
import {appConfig} from './app.config';
import {ConsoleTitles} from './core/page-title';

describe('appConfig', () => {
  it('builds the router with the console’s title strategy, with no circular dependency (NG0200)', () => {
    TestBed.configureTestingModule({providers: [...appConfig.providers, provideHttpClientTesting()]});
    expect(() => TestBed.inject(Router)).not.toThrow();
    expect(TestBed.inject(TitleStrategy)).toBeInstanceOf(ConsoleTitles);
  });
});
