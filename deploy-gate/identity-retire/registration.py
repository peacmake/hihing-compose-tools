"""Extend one-shot admission for a single hash-checked image on the existing deployment key."""
import json
import re


def adapt(source, manifest):
    spec=json.loads(manifest)
    if not (0<spec['bytes']<300_000_000 and re.fullmatch('[0-9a-f]{40}',spec['revision'])
            and all(re.fullmatch('[0-9a-f]{64}',spec[k]) for k in ('stageHash','sha256'))
            and all(re.fullmatch('sha256:[0-9a-f]{64}',spec[k]) for k in ('config','image'))):
        raise ValueError('release manifest')
    def change(marker,addition):
        nonlocal source
        if source.count(marker)!=1:
            raise ValueError('registration template changed')
        source=source.replace(marker,addition)
    marker='    printf \'%s\' \'DIGEST\' > "$dir/request"'
    change(marker,'    head -c '+str(spec['bytes']+1)+' > "$dir/image.tar.gz"\n'+marker)
    marker="        request = DIR / 'request'"
    change(marker,"""        image = DIR / 'image.tar.gz'
        image.touch(mode=0o200)
        os.chown(image,owner.pw_uid,owner.pw_gid)
"""+marker)
    marker='        result = sp.run('
    change(marker,"""        import runpy, json
        spec=json.loads(files['manifest.json'])
        if image.stat().st_size!=spec['bytes']:
            raise SystemExit('wrong image size')
        os.chown(image,0,0)
        image.chmod(0o444)
        with image.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=spec['sha256']:
                raise SystemExit('unapproved image')
        # Use the installed identity provisioning policy. No credential is sent to HS or put in argv.
        helper=Path('/usr/local/sbin/hihing-identity-stage0')
        if helper.is_symlink() or helper.stat().st_uid or helper.stat().st_mode & 0o022:
            raise SystemExit('identity helper permissions')
        policy=runpy.run_path(str(helper))
        cfg=json.loads(policy['trusted'](policy['ROOT']/'settings.json',0o600))
        policy['validate'](cfg)
        settings=json.dumps(dict(env=policy['environment']('java',cfg,True),
                                 gid=cfg['key_gid'],egress=cfg['egress_network_id']))
"""+marker)
    change('stdin=sp.DEVNULL','input=settings')
    return source
