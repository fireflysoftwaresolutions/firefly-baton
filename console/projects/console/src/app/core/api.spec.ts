import {provideHttpClient} from '@angular/common/http';
import {HttpTestingController, provideHttpClientTesting} from '@angular/common/http/testing';
import {TestBed} from '@angular/core/testing';
import {firstValueFrom} from 'rxjs';
import {ApiError, BatonApi} from './api';

describe('BatonApi', () => {
  let api: BatonApi;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({providers: [provideHttpClient(), provideHttpClientTesting()]});
    api = TestBed.inject(BatonApi);
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());

  it('fills path parameters, encoded, and leaves out empty query values', async () => {
    const answer = firstValueFrom(api.get('/v1/claims', {query: {project: 'prj_payments', live: true, holder: undefined, overlaps: 'src/api/**'}}));
    const request = http.expectOne((r) => r.url === '/v1/claims');
    expect(request.request.params.keys()).toEqual(['project', 'live', 'overlaps']);
    expect(request.request.params.get('overlaps')).toBe('src/api/**');
    request.flush({items: [], next_cursor: null});
    expect(await answer).toEqual({items: [], next_cursor: null});
    expect(api.url('/v1/claims/{claimId}', {path: {claimId: 'clm/1 2'}})).toBe('/v1/claims/clm%2F1%202');
  });

  it('sends an idempotency key on every write, the one given for a retry, and If-Match for versioned writes', async () => {
    void firstValueFrom(api.post('/v1/claims/{claimId}:break', {path: {claimId: 'clm_1'}, body: {reason: 'Ana is out today.'}}));
    const first = http.expectOne('/v1/claims/clm_1:break');
    expect(first.request.method).toBe('POST');
    expect(first.request.headers.get('Idempotency-Key')).toMatch(/^[0-9a-f-]{36}$/);
    first.flush({});
    void firstValueFrom(api.put('/v1/projects/{projectId}/policy', {path: {projectId: 'prj_1'}, body: {} as never, idempotencyKey: 'key-1', ifMatch: 6}));
    const second = http.expectOne('/v1/projects/prj_1/policy');
    expect(second.request.headers.get('Idempotency-Key')).toBe('key-1');
    expect(second.request.headers.get('If-Match')).toBe('"6"');
    second.flush({});
  });

  it('turns a problem answer into an ApiError that carries the problem', async () => {
    const answer = firstValueFrom(api.get('/v1/claims/{claimId}', {path: {claimId: 'clm_x'}}));
    http.expectOne('/v1/claims/clm_x').flush(
      {type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404},
      {status: 404, statusText: 'Not Found', headers: {'X-Request-Id': 'req_9'}},
    );
    const error = await answer.catch((failure: unknown) => failure);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).problem?.type).toBe('https://baton.firefly.dev/problems/not-found');
    expect((error as ApiError).requestId).toBe('req_9');
    expect((error as ApiError).unreachable).toBe(false);
  });

  it('keeps the moment a failure arrived, for the details a reader copies for an admin', async () => {
    vi.useFakeTimers({now: new Date('2026-12-21T09:42:07Z'), toFake: ['Date']});
    try {
      const answer = firstValueFrom(api.get('/v1/me'));
      http.expectOne('/v1/me').flush({type: 'https://baton.firefly.dev/problems/internal', title: 'internal', status: 500}, {status: 500, statusText: 'Internal Server Error', headers: {'X-Request-Id': 'req_5'}});
      const error = (await answer.catch((failure: unknown) => failure)) as ApiError;
      expect(error.at.toISOString()).toBe('2026-12-21T09:42:07.000Z');
    } finally {
      vi.useRealTimers();
    }
  });

  it('takes the request id from the problem’s instance, where baton’s server names it, when no header carries it', async () => {
    const answer = firstValueFrom(api.get('/v1/me'));
    http.expectOne('/v1/me').flush(
      {type: 'https://baton.firefly.dev/problems/unavailable', title: 'Internal error', status: 500, instance: 'req-4f1c9a2b7d3e8a60', slug: 'unavailable'},
      {status: 500, statusText: 'Internal Server Error'},
    );
    const error = (await answer.catch((failure: unknown) => failure)) as ApiError;
    expect(error.requestId).toBe('req-4f1c9a2b7d3e8a60');
  });

  it('says when baton did not answer at all', async () => {
    const answer = firstValueFrom(api.get('/v1/me'));
    http.expectOne('/v1/me').error(new ProgressEvent('error'), {status: 0});
    const error = (await answer.catch((failure: unknown) => failure)) as ApiError;
    expect(error.unreachable).toBe(true);
    expect(error.problem).toBeNull();
  });
});
