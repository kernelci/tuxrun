Name:      tuxrun
Version:   1.13.0
Release:   0%{?dist}
Summary:   command line tool for testing Linux with curated test suites
License:   MIT
URL:       https://tuxrun.org/
Source0:   %{pypi_source}


BuildRequires: git
BuildRequires: make
BuildRequires: python3-devel
BuildRequires: python3-flit
BuildRequires: python3-pip
BuildRequires: python3-pytest
BuildRequires: python3-pytest-cov
BuildRequires: python3-pytest-mock
BuildRequires: python3-yaml
BuildRequires: python3-jinja2
BuildRequires: python3-requests
BuildRequires: python3-argcomplete
BuildRequires: tuxlava >= 0.29.0
Requires: python3-argcomplete
Requires: python3-yaml
Requires: python3-jinja2
Requires: python3-requests
Requires: tuxlava >= 0.29.0

BuildArch: noarch

Requires: python3 >= 3.10

%global debug_package %{nil}

%description
TuxRun, is a command line tool for testing Linux on QEMU or FVP, using curated
test suites.  TuxRun is a part of TuxSuite, a suite of tools and services to
help with Linux kernel development.

%prep
%setup -q

%build
export FLIT_NO_NETWORK=1
make run
#make man
#make bash_completion

%check
python3 -m pytest test/

%install
mkdir -p %{buildroot}/usr/share/%{name}/
cp -r run %{name} %{buildroot}/usr/share/%{name}/
mkdir -p %{buildroot}/usr/bin
ln -sf ../share/%{name}/run %{buildroot}/usr/bin/%{name}
#mkdir -p %{buildroot}%{_mandir}/man1
#install -m 644 %{name}.1 %{buildroot}%{_mandir}/man1/
#mkdir -p %{buildroot}/usr/share/bash-completion/completions/
#install -m 644 bash_completion/%{name} %{buildroot}/usr/share/bash-completion/completions/

%files
/usr/share/%{name}
%{_bindir}/%{name}
#%{_mandir}/man1/%{name}.1*
#/usr/share/bash-completion/completions/%{name}

%doc README.md
%license LICENSE

%changelog
* Thu Dec 03 2026 Anders Roxell <anders.roxell@linaro.org> - 1.13.0-1
- Release 1.13.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.13.0

* Tue Nov 24 2026 Anders Roxell <anders.roxell@linaro.org> - 1.12.0-1
- Release 1.12.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.12.0

* Tue Sep 15 2026 Anders Roxell <anders.roxell@linaro.org> - 1.11.0-1
- Release 1.11.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.11.0

* Fri Jul 24 2026 Anders Roxell <anders.roxell@linaro.org> - 1.10.0-1
- Release 1.10.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.10.0

* Wed Jun 17 2026 Anders Roxell <anders.roxell@linaro.org> - 1.9.0-1
- Release 1.9.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.9.0

* Thu May 28 2026 Anders Roxell <anders.roxell@linaro.org> - 1.8.0-1
- Release 1.8.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.8.0

* Mon Mar 09 2026 Anders Roxell <anders.roxell@linaro.org> - 1.7.0-1
- Release 1.7.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.7.0

* Thu Mar 05 2026 Anders Roxell <anders.roxell@linaro.org> - 1.6.0-1
- Release 1.6.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.6.0

* Wed Feb 25 2026 Anders Roxell <anders.roxell@linaro.org> - 1.5.0-1
- Release 1.5.0. See: https://github.com/kernelci/tuxrun/releases/tag/v1.5.0

* Fri Nov 21 2025 Anders Roxell <anders.roxell@linaro.org> - 1.4.0-1
- Release 1.4.0. See: https://gitlab.com/Linaro/tuxrun/-/tags/v1.4.0


* Mon Oct 11 2021 Antonio Terceiro <antonio.terceiro@linaro.org> - 0.11.0-1
- Initial version of the package
