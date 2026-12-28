"""Only mock transports and a loopback proxy. No internet, tokens or real settings."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socketserver
import tempfile
import threading
from unittest import TestCase
from unittest.mock import Mock,patch
from urllib import request

from pyappify import package_update as pu
import update_proxy as proxy
import update_sources as sources

API='https://api.github.com/repos/owner/project/releases'
BUNDLE='https://release-assets.githubusercontent.com/github-production-release-asset/test'
ADDRESS='http://127.0.0.1:7890'


class UpdateProxy(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(pu,'find_app_dir',return_value=str(self.root)))
        self.env=dict(os.environ)

    def test_persisted_settings_are_separate_from_package_and_cdk(self):
        original=self.root/pu.SETTINGS_FILE
        original.write_text('{"source":"github"}',encoding='utf8')
        self.assertEqual(proxy.load(),proxy.DEFAULT)
        proxy.save('manual',ADDRESS+'/')
        self.assertEqual(proxy.load(),('manual',ADDRESS))
        proxy.save('system',ADDRESS)
        self.assertEqual(proxy.load(),('system',''))
        self.assertNotIn(ADDRESS,(self.root/proxy.FILE).read_text('utf8'))
        self.assertEqual(json.loads(original.read_bytes()),dict(source='github'))
        self.assertEqual(self.env,dict(os.environ))

    def test_credentials_paths_and_invalid_addresses_are_never_saved(self):
        for url in ['http://user:secret@host:8080','https://host:50','//host:7890','http://host:99999',
                    'http://host:0','http://host/path','http://host:80?q','http://host:80#x',
                    'http://bad host:60','http://::1:9999','http://localhost:2\nx',
                    'http://host-:80','http://a.-proxy:80','http://a..proxy:80',
                    'http://'+'a'*64+'.local:80']:
            with self.subTest(url=url),self.assertRaises(ValueError) as e:proxy.save('manual',url)
            self.assertNotIn('secret',str(e.exception))
        self.assertFalse((self.root/proxy.FILE).exists())
        self.assertEqual(proxy.validate('manual','http://[::1]:8080')[1],'http://[::1]:8080')
        self.assertEqual(proxy.validate('manual','http://Node-2.local:8080')[1],'http://Node-2.local:8080')

    def test_registry_with_only_no_proxy_environment(self):
        with patch.object(request,'getproxies_registry',return_value={'http':ADDRESS},create=True), \
             patch.dict(os.environ,{'NO_PROXY':'localhost,127.0.0.1'},clear=True), \
             patch.object(request,'ProxyHandler',wraps=request.ProxyHandler) as handler, \
             patch.object(request,'build_opener') as build:
            proxy.opener('system','')
            handler.assert_called_once_with({'https':ADDRESS})
            build.assert_called_once()
            proxy.opener('direct','')
            self.assertEqual(handler.call_args.args,({},))

    def test_only_manual_tunnel_ignores_system_bypass(self):
        # Inspect the HTTPS target before any connection is possible.
        targets=[]
        def inspect(req):
            targets.append((req.host,req._tunnel_host))
            raise OSError('offline')
        with patch.object(request,'getproxies_registry',return_value={'https':ADDRESS},create=True), \
             patch.object(request,'proxy_bypass',return_value=True), \
             patch.object(request.HTTPSHandler,'https_open',side_effect=inspect):
            for mode in ('manual','system','direct'):
                proxy.save(mode,ADDRESS)
                with proxy.github_requests(),self.assertRaises(OSError):
                    pu._open(API,1)
        self.assertEqual(targets,[('127.0.0.1:7890','api.github.com'),
                                  ('api.github.com',None),('api.github.com',None)])

    def test_broken_github_setting_does_not_block_explicit_mirror(self):
        (self.root/proxy.FILE).write_text('{',encoding='utf8')
        cancel=threading.Event()
        with patch.object(sources,'selected',return_value='mirrorchyan'), \
             patch.object(sources,'_versions',return_value=['v1']) as versions, \
             patch.object(sources,'_download',return_value='job') as download:
            self.assertEqual(sources.versions(False,1,cancel),['v1'])
            self.assertEqual(sources.download('v1',1,cancel,'mirrorchyan'),'job')
            versions.assert_called_once_with(False,1,cancel,'mirrorchyan')
            download.assert_called_once_with('v1',1,cancel,'mirrorchyan')
            with self.assertRaises(ValueError):sources.versions(False,1,cancel,'github')
            with self.assertRaises(ValueError):sources.download('v1',1,cancel,'github')
            self.assertFalse(sources._download_lock.locked())

    def test_parallel_requests_keep_default_and_mirror_transport(self):
        proxy.save('manual',ADDRESS)
        other='https://mirrorchyan.com/api/resources/test'
        custom=Mock()
        with patch.object(pu,'_open') as original,patch.object(proxy,'opener',return_value=custom):
            with proxy.github_requests():
                pu._open(API,3)
                pu._open(other,2)
                pu._open('https://github.com.example.net/test',1)
                with ThreadPoolExecutor(1) as pool:pool.submit(pu._open,API,1).result(timeout=10)
                with proxy.github_requests():pu._open(BUNDLE,6)
                pu._open(API,4)
            self.assertIs(pu._open,original)
            self.assertEqual([a.args[0] for a in original.call_args_list],[other,'https://github.com.example.net/test',API])
            self.assertEqual([a.args[0].full_url for a in custom.open.call_args_list],[API,BUNDLE,API])
        self.assertEqual(self.env,dict(os.environ))

    def test_check_and_download_route_automatic_source_and_restore_after_error(self):
        proxy.save('manual',ADDRESS)
        cancel=threading.Event()
        old=pu._open
        handler=Mock()
        def exercise(*a,**kw):
            pu._open(API,2)
            pu._open(BUNDLE,3)
            return True
        with patch.object(proxy,'opener',return_value=handler), \
             patch.object(sources,'selected',return_value=None), \
             patch.object(sources.pyappify,'get_versions',side_effect=exercise), \
             patch.object(pu,'update_to_version',side_effect=exercise):
            self.assertTrue(sources.versions(False,3,cancel))
            self.assertTrue(sources.download('v1.2.3',3,cancel))
            self.assertEqual(handler.open.call_count,4)
            handler.open.side_effect=OSError('private-error')
            with self.assertRaises(OSError) as error:sources.versions(False,3,cancel)
            self.assertNotIn('private-error',str(error.exception))
            self.assertIs(pu._open,old)
            cancel.set()
            with self.assertRaises(InterruptedError):sources.download('v1.2.3',3,cancel)
            self.assertIs(pu._open,old)

    def test_release_redirect_drops_credentials_and_rejects_downgrade(self):
        req=request.Request(API,headers={'Authorization':'token test','Cookie':'sample','Proxy-Authorization':'dummy'})
        handler=proxy._Redirect()
        redirect=handler.redirect_request(req,None,302,'found',{},BUNDLE)
        self.assertFalse(redirect.has_header('Authorization'))
        self.assertFalse(redirect.has_header('Cookie'))
        self.assertFalse(redirect.has_header('Proxy-authorization'))
        self.assertEqual(redirect.full_url,BUNDLE)
        for bad in ('http://github.com/repo','https://example.net/a','https://@github.com/a',
                    'https://github.com:8443/a','https://api.github.com.example.net/a'):
            with self.assertRaises(OSError):handler.redirect_request(req,None,302,'found',{},bad)

    def test_scoped_https_connect_targets_with_loopback_proxy(self):
        observed=[]
        class LocalProxy(socketserver.StreamRequestHandler):
            def handle(self):
                observed.append(self.rfile.readline(256).split()[1])
                self.wfile.write(b'HTTP/1.1 502 Proxy test\r\nContent-Length: 0\r\n\r\n')
        with socketserver.TCPServer(('127.0.0.1',0),LocalProxy) as server:
            worker=threading.Thread(target=server.serve_forever,args=(.04,),daemon=True)
            worker.start()
            try:
                proxy.save('manual',f'http://127.0.0.1:{server.server_address[1]}')
                with patch('urllib.request.proxy_bypass',return_value=False),proxy.github_requests():
                    for url in (API,'https://github.com/owner/project/releases/download/v1/update.json',BUNDLE):
                        with self.assertRaises(OSError):pu._open(url,2)
            finally:
                server.shutdown()
                worker.join(2)
        self.assertEqual(observed,[b'api.github.com:443',b'github.com:443',b'release-assets.githubusercontent.com:443'])
