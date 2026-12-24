import {HttpClient, provideHttpClient, withInterceptors} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {firstValueFrom} from 'rxjs';
import {ReadOnlyState, readOnlyInterceptor} from './read-only';

const UNAVAILABLE = {type: 'https://baton.firefly.dev/problems/unavailable', status: 503, title: 'unavailable'};

describe('readOnlyInterceptor', () => {
  let http: HttpTestingController;
  let client: HttpClient;
  let state: ReadOnlyState;

  beforeEach(() => {
    TestBed.configureTestingModule({providers: [provideHttpClient(withInterceptors([readOnlyInterceptor])), provideHttpClientTesting()]});
    http = TestBed.inject(HttpTestingController);
    client = TestBed.inject(HttpClient);
    state = TestBed.inject(ReadOnlyState);
  });

  const answer = (method: 'GET' | 'POST', body: object, status = 200) => {
    void firstValueFrom(method === 'GET' ? client.get('/v1/claims') : client.post('/v1/claims', {})).catch(() => undefined);
    http.expectOne({method, url: '/v1/claims'}).flush(body, {status, statusText: status === 200 ? 'OK' : 'Error'});
  };

  it('turns read-only on when a write answers 503 unavailable, and off once a write goes through again', () => {
    answer('POST', UNAVAILABLE, 503);
    expect(state.active()).toBe(true);
    answer('POST', {id: 'clm_1'});
    expect(state.active()).toBe(false);
  });

  it('leaves it as it is for a read, and for a write that fails for another reason', () => {
    answer('GET', UNAVAILABLE, 503);
    expect(state.active()).toBe(false);
    answer('POST', {...UNAVAILABLE, status: 500}, 500);
    expect(state.active()).toBe(false);
    answer('POST', {...UNAVAILABLE, type: 'https://baton.firefly.dev/problems/internal'}, 503);
    expect(state.active()).toBe(false);
  });

  it('keeps read-only on while reads go through', () => {
    answer('POST', UNAVAILABLE, 503);
    answer('GET', {items: []});
    expect(state.active()).toBe(true);
  });
});
