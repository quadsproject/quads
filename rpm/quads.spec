#### NOTE: if building locally you may need to do the following:
####
#### yum install rpmdevtools -y
#### spectool -g -R rpm/quads.spec
####
#### At this point you can use rpmbuild -ba quads.spec
#### this is because our Source0 is a remote Github location
####
#### Our upstream repository is located here:
#### https://copr.fedorainfracloud.org/coprs/quadsdev/QUADS
####
#### Note: quads-dev = latest development branch or changes
####       quads     = latest stable release

%define name quads-dev
%define reponame quads
%define branch development
%define version 3.0.6
%define build_timestamp %{lua: print(os.date("%Y%m%d"))}

Summary: Automated future scheduling, documentation, end-to-end provisioning and assignment of servers and networks.
Name: %{name}
Version: %{version}
Release: %{build_timestamp}
Source0: https://github.com/quadsproject/quads/archive/%{branch}.tar.gz#/%{name}-%{version}-%{release}.tar.gz
License: GPLv3
BuildRoot: %{_tmppath}/%{name}-buildroot
Prefix: /opt/quads
BuildArch: noarch
Vendor: QUADS Project
Packager: QUADS Project
BuildRequires: python3-devel
BuildRequires: python3-setuptools
Requires: postfix >= 3.0
Requires: python3 >= 3.11
Requires: python3-jinja2 >= 3.0.3
Requires: python3-werkzeug >= 3.0.6
Requires: nginx >= 1.0
Requires: python3-gunicorn >= 15.0
Requires: python3-passlib >= 1.7
Requires: python3-PyYAML >= 6.0
Requires: python3-requests >= 2.28.1
Requires: python3-aiohttp >= 3.8.5
Requires: python3-distlib >= 0.2
Requires: git >= 2.1
Requires: cronie >= 1.0
Requires: policycoreutils-python-utils >= 3.5
Requires: ipmitool >= 1.8.0
# badfish is packaged for Fedora only; require it where it resolves and let
# EL hosts provide it out-of-band (the plugin imports it lazily).
%if 0%{?fedora}
Requires: badfish >= 1.10.1
%endif
Requires: python3-paramiko >= 2.12
Requires: python3-wtforms >= 2.2.0
Requires: python3-pexpect >= 4.8.0
Requires: python3-argcomplete >= 2.0.0
Requires: python3-requests >= 2.28.1
Requires: python3-jsonpath-ng >= 1.5
Requires: haveged >= 1.8
Requires: python3-GitPython >= 3.1.40
Requires: python3-flask >= 3.0.3
Requires: python3-flask+async >= 3.0.3
Requires: python3-flask-wtf >= 1.0.1
Requires: python3-flask-sqlalchemy >= 2.5.1
Requires: python3-flask-principal >= 0.4.0
Requires: python3-flask-login >= 0.6.2
Requires: python3-flask-security-too >= 4.1.5
Requires: python3-flask-migrate >= 3.1.0
Requires: python3-flask-httpauth >= 4.8.0
Requires: python3-flask-cors >= 3.0.10
Requires: python3-jwt >= 1.6.4
Requires: python3-dotenv >= 0.19.2
Requires: python3-sqlalchemy >= 1.4.50
Requires: python3-psycopg2 >= 2.9.6
Requires: python3-gunicorn >= 20.1.0
Requires: python3-validators >= 0.20.0
Requires: python3-markdown >= 3.0.0
Requires: python3-rich >= 13.9.4
Requires: python3-authlib >= 1.3.0
Requires: logrotate >= 3.0
Requires: postgresql >= 15.4
Requires: postgresql-server >= 15.4

AutoReq: no

Url: https://quads.dev

%description

Create and manage a date/time based schedule for machine allocations
Drive system provisioning and network switch changes based on workload assignment via external commands
Automated network and provisioning validation prior to delivering sets of machines/networks to users.
Provide user-views of bare-metal systems in Foreman.
Manage PDU power sockets for connected bare-metal systems.
Generates instackenv.json for each OpenStack environment.
Automatically generate documentation to illustrate current status:
 * Current system details
 * Current workloads and assignments
 * Current ownership and resource utilization links (grafana/collectd)
 * Total duration and time remaining in system assignments
Query scheduling data to determine future availability
Generates a monthly, auto-updated calendar of machine assignments
Generates a per-month visualization map for per-machine allocations to assignments.
JIRA integration.
IRC and webhook bot and email notifications for new provisioning tasks and ones ending completion

%prep
%autosetup -n %{reponame}-%{branch}

%build
%py3_build

%install
rm -rf %{buildroot}
mkdir %{buildroot}%{prefix} -p
mkdir %{buildroot}/etc/systemd/system/ -p
mkdir %{buildroot}/etc/profile.d/ -p
mkdir %{buildroot}/etc/logrotate.d/ -p
mkdir %{buildroot}/etc/nginx/conf.d/ -p
mkdir %{buildroot}/etc/postfix/postfix-files.d/ -p
mkdir %{buildroot}%{python3_sitelib}/quads/ -p
mkdir %{buildroot}%{prefix}/migrations -p
mkdir -p %{buildroot}%{prefix}/plugins
mkdir -p %{buildroot}%{prefix}/plugins/chat
mkdir -p %{buildroot}%{prefix}/plugins/cloud
mkdir -p %{buildroot}%{prefix}/plugins/dayzero
mkdir -p %{buildroot}%{prefix}/plugins/email
mkdir -p %{buildroot}%{prefix}/plugins/hardware
mkdir -p %{buildroot}%{prefix}/plugins/provisioners
mkdir -p %{buildroot}%{prefix}/plugins/release
mkdir -p %{buildroot}%{prefix}/plugins/switches
mkdir -p %{buildroot}%{prefix}/plugins/ticketing
mkdir -p %{buildroot}%{prefix}/plugins/validators
mkdir %{buildroot}%{prefix}/templates -p
tar cf - conf | ( cd %{buildroot}%{prefix} ; tar xvpBf - )
cp -rf systemd/quads-server.service %{buildroot}/etc/systemd/system/
cp -rf systemd/quads-web.service %{buildroot}/etc/systemd/system/
cp -rf systemd/quads-db.service %{buildroot}/etc/systemd/system/
cp -rf conf/logrotate_quads.conf %{buildroot}/etc/logrotate.d/
cp -rf cron/quads %{buildroot}/opt/quads/conf/quads.cron.example
cp -rf container/etc/nginx/conf.d/apiv3.conf %{buildroot}/etc/nginx/conf.d/
cp -rf container/etc/nginx/conf.d/apiv3_ssl.conf.example %{buildroot}/etc/nginx/conf.d/
cp -rf container/etc/postfix/postfix-files.d/quads.cf %{buildroot}/etc/postfix/postfix-files.d/
cp -rf migrations/* %{buildroot}%{prefix}/migrations/
cp -rf src/quads/templates/* %{buildroot}%{prefix}/templates
echo 'export SQLALCHEMY_DATABASE_URI="postgresql://postgres:postgres@localhost:5432/quads"' > %{buildroot}/etc/profile.d/quads.sh
echo 'eval "$(register-python-argcomplete quads)"' >> %{buildroot}/etc/profile.d/quads.sh

%py3_install

%clean
rm -rf %{buildroot}

%files
%doc README.md
%license LICENSE
/etc/systemd/system/quads-web.service
/etc/systemd/system/quads-server.service
/etc/systemd/system/quads-db.service
/etc/profile.d/quads.sh
/etc/nginx/*
/opt/quads/conf/logrotate_quads.conf
/opt/quads/conf/quads.cron.example
/opt/quads/migrations/*
/opt/quads/templates/*
%config(noreplace) %dir /opt/quads/plugins
%config(noreplace) %dir /opt/quads/plugins/chat
%config(noreplace) %dir /opt/quads/plugins/cloud
%config(noreplace) %dir /opt/quads/plugins/dayzero
%config(noreplace) %dir /opt/quads/plugins/email
%config(noreplace) %dir /opt/quads/plugins/hardware
%config(noreplace) %dir /opt/quads/plugins/provisioners
%config(noreplace) %dir /opt/quads/plugins/release
%config(noreplace) %dir /opt/quads/plugins/switches
%config(noreplace) %dir /opt/quads/plugins/ticketing
%config(noreplace) %dir /opt/quads/plugins/validators
/usr/bin/quads
%config(noreplace) /opt/quads/conf/quads.yml
%config(noreplace) /opt/quads/conf/quadsweb.yml
%config(noreplace) /opt/quads/conf/selfservice.yml
%config(noreplace) /opt/quads/conf/vlans.yml
%config(noreplace) /opt/quads/conf/plugins.yml
%config(noreplace) /opt/quads/conf/oauth.yml
%config(noreplace) /opt/quads/conf/hosts_metadata.yml
%config(noreplace) /opt/quads/conf/idrac_interfaces.yml
%config(noreplace) /etc/logrotate.d/logrotate_quads.conf
%config(noreplace) /etc/postfix/postfix-files.d/quads.cf
%exclude %{python3_sitelib}/quads/templates

%{python3_sitelib}/quads/
%{python3_sitelib}/quads-*.egg-info/

%post
/usr/bin/mkdir -p /opt/quads/db/data/
/usr/bin/mkdir -p /opt/quads/web/visual/
/usr/bin/mkdir -p /opt/quads/web/instack/
/usr/bin/mkdir -p /opt/quads/lshw/
/usr/bin/mkdir -p /opt/quads/plugins/chat
/usr/bin/mkdir -p /opt/quads/plugins/cloud
/usr/bin/mkdir -p /opt/quads/plugins/dayzero
/usr/bin/mkdir -p /opt/quads/plugins/email
/usr/bin/mkdir -p /opt/quads/plugins/hardware
/usr/bin/mkdir -p /opt/quads/plugins/provisioners
/usr/bin/mkdir -p /opt/quads/plugins/release
/usr/bin/mkdir -p /opt/quads/plugins/switches
/usr/bin/mkdir -p /opt/quads/plugins/ticketing
/usr/bin/mkdir -p /opt/quads/plugins/validators
/usr/bin/chown -R postgres:postgres /opt/quads/db/
/usr/bin/chcon -Rt postgresql_db_t /opt/quads/db/data
/usr/sbin/semanage port -a -t http_port_t -p tcp 5000 2>/dev/null
/usr/sbin/semanage port -a -t http_port_t -p tcp 5001 2>/dev/null
/usr/sbin/semanage fcontext -a -t postgresql_db_t "/opt/quads/db/data(/.*)?" 2>/dev/null
/usr/sbin/restorecon -R /opt/quads/db/data
/usr/sbin/setsebool httpd_can_network_connect 1 -P
/usr/bin/systemctl enable quads-db
/usr/bin/systemctl enable quads-server
/usr/bin/systemctl enable quads-web
/usr/bin/systemctl enable nginx
/usr/bin/systemctl enable haveged
/usr/bin/systemctl disable abrtd 2>/dev/null
/usr/bin/systemctl stop abrtd 2>/dev/null
/usr/bin/systemctl disable abrt-oops 2>/dev/null
/usr/bin/systemctl stop abrt-oops 2>/dev/null
/usr/bin/systemctl disable abrt-vmcore 2>/dev/null
/usr/bin/systemctl stop abrt-vmcore 2>/dev/null
/usr/bin/systemctl disable abrt-journal-core 2>/dev/null
/usr/bin/systemctl stop abrt-journal-core 2>/dev/null
/usr/bin/systemctl disable abrt-xorg 2>/dev/null
/usr/bin/systemctl stop abrt-xorg 2>/dev/null
/usr/bin/systemctl disable abrt-pstoreoops 2>/dev/null
/usr/bin/systemctl stop abrt-pstoreoops 2>/dev/null
/usr/bin/systemctl daemon-reload
source /etc/profile.d/quads.sh
# New Installation Steps Only
if [ "$1" -eq 1 ]; then
    mkdir -p /var/run/postgresql
    chown -R postgres:postgres /var/run/postgresql
    /usr/bin/chcon -Rt postgresql_var_run_t /run/postgresql
    /usr/sbin/semanage fcontext -a -t postgresql_var_run_t /run/postgresql 2>/dev/null
    /usr/sbin/restorecon -R /run/postgresql
    /usr/bin/postgresql-setup --initdb --unit quads-db --port 5432
    sed -i 's/ident/password/g' /opt/quads/db/data/pg_hba.conf
    /usr/bin/systemctl start quads-db
    /usr/bin/systemctl start haveged
    /usr/bin/crontab /opt/quads/conf/quads.cron.example
    cd /var/lib/pgsql && sudo -u postgres psql -c "ALTER USER postgres WITH PASSWORD 'postgres';"
    /usr/bin/systemctl start nginx
fi

# Flag for %posttrans so it knows this is an upgrade
if [ "$1" -eq 2 ]; then
    mkdir -p /var/lib/rpm-state/%{name}
    touch /var/lib/rpm-state/%{name}/upgrade_pending
    # idrac_interfaces.yml ships %config(noreplace), so an edited file keeps the
    # old keys on upgrade. Migrate them to the scheme badfish derives
    # ({type}_{blade}_{model}, no _interfaces suffix). Idempotent.
    if [ -f /opt/quads/conf/idrac_interfaces.yml ]; then
        sed -i -E 's/^(#?)(director|foreman)_([a-z0-9]+)_(b[0-9]+)_interfaces:/\1\2_\4_\3:/' /opt/quads/conf/idrac_interfaces.yml
        sed -i -E 's/^(#?)([a-z0-9_]+)_interfaces:/\1\2:/' /opt/quads/conf/idrac_interfaces.yml
    fi
fi

if [ "$1" -eq 1 ]; then
echo "======================================================="
echo " Start QUADS and initialize DB for first time installs "
echo "======================================================="
echo "                                                       "
echo "        systemctl start quads-{db,server,web}          "
echo "                                                       "
echo "        flask --app quads.server.app init-db           "
echo "                                                       "
echo "======================================================="
fi

%posttrans
if [ -f /var/lib/rpm-state/%{name}/upgrade_pending ]; then
    source /etc/profile.d/quads.sh
    find /opt/quads/migrations/versions -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
    /usr/bin/systemctl start quads-db
    for i in $(seq 1 30); do
        /usr/bin/pg_isready -q && break
        sleep 1
    done
    # If alembic_version table is missing the DB was created via flask init-db
    # without migration tracking. Stamp head so upgrade only applies new migrations.
    if ! sudo -u postgres psql -d quads -tAc "SELECT version_num FROM alembic_version LIMIT 1" 2>/dev/null | grep -q .; then
        cd /opt/quads && flask --app quads.server.app db stamp head
    fi
    cd /opt/quads && TZ=UTC flask --app quads.server.app db upgrade
    if ! TZ=UTC flask --app quads.server.app check-timezones; then
        echo "WARNING: QUADS requires the application and database to both run in UTC." >&2
        echo "         API timestamps will be mislabeled until this is corrected (issue #709)." >&2
    fi
    /usr/bin/systemctl restart quads-server
    /usr/bin/systemctl restart quads-web
    rm -rf /var/lib/rpm-state/%{name}
fi

%preun
if [ "$1" -eq 0 ]; then
    /usr/bin/systemctl disable quads-web
    /usr/bin/systemctl disable quads-server
    /usr/bin/systemctl disable quads-db
fi;
:;

%postun
find /opt/quads/ | grep -E "(/__pycache__$|\.pyc$|\.pyo$)" | xargs rm -rf

%changelog

* Sun Nov 29 2026 Will Foster <wfoster@redhat.com>
* release 3.0.6
* maintenance/hardening release
* several core validation fixes

* Mon Nov 02 2026 Will Foster <wfoster@redhat.com>
* release 3.0.4
* bug fixes and features
* classic Arista switch support

* Wed Sep 30 2026 Will Foster <wfoster@redhat.com>
* release 3.0.2
* Bugfix and maintenance release

* Tue Sep 15 2026 Will Foster <wfoster@redhat.com>
* release 3.0.0
* plugin architecture
* SSO/oauth2
* polling/status API
* dayzero, cloud_command
* too many features and fixes to mention

* Wed Sep 02 2026 Will Foster <wfoster@redhat.com>
- fix: API timestamps are serialized as real UTC (issue #709)
- require the application and database to both run in UTC
- add "flask --app quads.server.app check-timezones" deploy verification

* Thu Mar 05 2026 Will Foster <wfoster@redhat.com>
- 2.2.6 release
- bootmode feature to manage BIOS and EFI
- adjust for stricter python3.14 event_loop usage
- other fixes


* Mon Oct 06 2025 Will Foster <wfoster@redhat.com>
- 2.2.4 release
- add per-server metadata page generation
- add network topography feature
- add available UI filters for nics, disks, gpu
- lots of other small features and fixes

* Tue May 27 2025 Will Foster <wfoster@redhat.com>
- 2.2.2 release
- add boot_order feature for clouds
- performance improvements to M&R
- better logging for self-scheduling
- other fixes

* Tue Apr 08 2025 Will Foster <wfoster@redhat.com>
- 2.2.0 Beta release
- self-scheduling feature
- GPU hardware filtering
- quads-web dark theme

* Mon Dec 09 2024 Will Foster <wfoster@redhat.com>
- 2.1.6 Release
- Add notify_tenant.py tool
- Add ls notifications and mod notifications
- quads-web fixes, updates, add lab_name

* Fri Nov 15 2024 Will Foster <wfoster@redhat.com>
- 2.1.5 Release

* Wed Oct 02 2024 Will Foster <wfoster@redhat.com>
- 2.1.0 Release

* Wed Sep 25 2024 Will Foster <wfoster@redhat.com>
- 2.1.0 Alpha
- Remove Wordpress entirely, serve wiki from quads-web

* Thu Sep 19 2024 Will Foster <wfoster@redhat.com>
- 2.0.5 Release
- multiple roles support to auth
- webui fixes/updates
- packaging fixes
- huge performance improvement to quads --regen-heatmap
- SELinux support for QUADS
- filter added to available API endpoint
- many other bug fixes

* Thu Jun 20 2024 Will Foster <wfoster@redhat.com>
* 2.0.0 Release

* Thu May 30 2024 Will Foster <wfoster@redhat.com>
* 2.0.0 Alpha release

* Mon Jan 29 2024 Will Foster <wfoster@redhat.com>
- Testing 2.0.0 packaging WIP

* Tue Oct 31 2023 Will Foster <wfoster@redhat.com>
- 1.1.8 release
- added --cloud filter to --ls-available
- added argparse for ommitting systems validation
- added better host build checks
- quads-cli --host now shows the host environment
- host metadata export now writes a file copy to disk
- many bug fixes

* Wed Feb 08 2023 Will Foster <wfoster@redhat.com>
- 1.1.7 release
- no-op network moves for move-and-rebuild
- lshw2meta / lshw hardware metadata gathering tool
- many, many fixes
- several other features
- this will be the last 1.1 series release

* Thu Feb 03 2022 Will Foster <wfoster@redhat.com>
- 1.1.6 release
- added jira token auth
- added --skip-network to validate_env.py
- added ls_switch_conf.py tool
- added lshw.py tool
- autocomplete for via python3-argcomplete
- bug fixes
- refactoring

* Tue May 11 2021 Will Foster <wfoster@redhat.com>
- 1.1.5 release
- added JIRA integration/tools
- added --host-list for --add-schedule
- color coding and priority for --ls-available
- added --retire --unretire and --ls-retire feature
- bug fixes

* Thu Dec 17 2020 Will Foster <wfoster@redhat.com>
- 1.1.4.1 release
- added --extend and --shrink
- small set of bug fixes

* Tue Nov 24 2020 Will Foster <wfoster@redhat.com>
- 1.1.4 release
- bare-metal host metadata model implemented
- quads-cli now has --mod-cloud functionality
- quads-cli now has --extend-cloud functionality
- quads-cli manages broken systems now with
  --mark-broken, --mark-repaired and --ls-broken
- asyncio enhancements
- flask-based --ls-available ui tech preview, new
  service 'quads-web'
- --ls-available now has --filter capability
- bug fixes for quads and badfish

* Tue Apr 07 2020 Will Foster <wfoster@redhat.com>
- 1.1.3 release

* Wed Jan 08 2020 Will Foster <wfoster@redhat.com>
- 1.1.2 release

* Thu Oct 31 2019 Will Foster <wfoster@redhat.com>
- 1.1.1 release

* Fri Aug 23 2019 Will Foster <wfoster@redhat.com>
- 1.1.0 final release
- asyncio implemented for provisioning

* Thu Mar 21 2019 Will Foster <wfoster@redhat.com>
- 1.1.0 release version bump
- Remove mongodb and mongodb-server deps due to
  removal from Fedora30

* Fri Mar 08 2019 Will Foster <wfoster@redhat.com>
- Fixes for PYTHONPATH for quads-cli
- Bump minor release for COPR builds
- Remove unneeded libs, deprecated tools

* Mon Feb 25 2019 Will Foster <wfoster@redhat.com>
- Initial packaging work for 1.1 beta
- This is a work-in-progress, full 1.1 changes will arrive when this fully
  builds.

* Wed Feb 13 2019 Will Foster <wfoster@redhat.com>
- Bump version to match 1.0.2 tag
- Bug fixes in wiki generation and VLAN stub creation
- Removal of bin/quads.py in lieu of quads-cli
- Lots of documentation updates and additions
- Fixes to Juniper automation to rollback uncommitted changes

* Thu Nov 22 2018 Will Foster <wfoster@redhat.com>
- Bump version to match 1.0.1 tag
- PDU control feature added - issue #100
- Public VLAN management added into cloud definitions - issue #192
- We can now check against broken hosts in Foreman if broken_state
  host parameter is set before allowing those machines to be scheduled - issue #190

* Fri Apr 20 2018 Will Foster <wfoster@redhat.com>
- Bump version to match 1.0.0 tag

* Fri Oct 20 2017 Will Foster <wfoster@redhat.com>
- Add httpd dependency and visualization image files

* Wed Aug 30 2017 Will Foster <wfoster@redhat.com>
- Initial spec file and package into RPM
- This will be available in Fedora COPR, updated in sync with master
  - https://copr.fedorainfracloud.org/coprs/quadsdev/QUADS/
