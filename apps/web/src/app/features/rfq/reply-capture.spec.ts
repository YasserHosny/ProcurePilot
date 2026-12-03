import { provideHttpClient, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { environment } from '../../../environments/environment';
import { RfqReplyCapture } from './reply-capture';

describe('RfqReplyCapture', () => {
  let service: RfqReplyCapture;
  let httpMock: HttpTestingController;
  const url = `${environment.apiBaseUrl}/tenants/email-config`;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting()],
    });
    service = TestBed.inject(RfqReplyCapture);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify());

  function isOff(): boolean | undefined {
    let result: boolean | undefined;
    service.isOff().subscribe((off) => (result = off));
    return result;
  }

  it('is off when email ingestion is disabled', () => {
    let result: boolean | undefined;
    service.isOff().subscribe((off) => (result = off));
    httpMock.expectOne(url).flush({ enabled: false });
    expect(result).toBeTrue();
  });

  it('is on when email ingestion is enabled', () => {
    let result: boolean | undefined;
    service.isOff().subscribe((off) => (result = off));
    httpMock.expectOne(url).flush({ enabled: true });
    expect(result).toBeFalse();
  });

  it('is off when the workspace has never set up email ingestion (404)', () => {
    let result: boolean | undefined;
    service.isOff().subscribe((off) => (result = off));
    httpMock.expectOne(url).flush({ code: 'not_found' }, { status: 404, statusText: 'Not Found' });
    expect(result).toBeTrue();
  });

  it('does not warn when the settings cannot be read for another reason', () => {
    let result: boolean | undefined;
    service.isOff().subscribe((off) => (result = off));
    httpMock.expectOne(url).flush({}, { status: 500, statusText: 'Server Error' });
    expect(result).toBeFalse();
  });

  it('asks the server each time, so a settings change is picked up', () => {
    isOff();
    httpMock.expectOne(url).flush({ enabled: false });
    isOff();
    httpMock.expectOne(url).flush({ enabled: true });
  });
});
