Summary:	SDDS Epics database tools
Name:		SDDSEpicsToolKit
License:	EPICS Open license http://www.aps.anl.gov/epics/license/open.php
Group:		Applications/Databases
URL: 		https://www.aps.anl.gov/Accelerator-Operations-Physics
Packager: 	Robert Soliday <soliday@aps.anl.gov>
Prefix:		%{_bindir}
Autoreq:	0
Version: 6.0.0
Release:	1
Source: %{name}-%{version}.tar.gz

%define debug_package %{nil}
%undefine __check_files
%description
Binary package for the Self Describing Data Sets database software. 

%prep
%setup

%build
%install
mkdir -p %{buildroot}%{_bindir}
install -s -m 755 caRepeater %{buildroot}%{_bindir}/caRepeater
install -s -m 755 cawait %{buildroot}%{_bindir}/cawait
install -s -m 755 cavput %{buildroot}%{_bindir}/cavput
install -s -m 755 cavget %{buildroot}%{_bindir}/cavget
install -s -m 755 sddsvmonitor %{buildroot}%{_bindir}/sddsvmonitor
install -s -m 755 sddsvexperiment %{buildroot}%{_bindir}/sddsvexperiment
install -s -m 755 sddssynchlog %{buildroot}%{_bindir}/sddssynchlog
install -s -m 755 sddsstatmon %{buildroot}%{_bindir}/sddsstatmon
install -s -m 755 sddsmonitor %{buildroot}%{_bindir}/sddsmonitor
install -s -m 755 sddsexperiment %{buildroot}%{_bindir}/sddsexperiment
install -s -m 755 MV20image2sdds %{buildroot}%{_bindir}/MV20image2sdds
install -s -m 755 squishPVs %{buildroot}%{_bindir}/squishPVs
install -s -m 755 sddswmonitor %{buildroot}%{_bindir}/sddswmonitor
install -s -m 755 sddssnapshot %{buildroot}%{_bindir}/sddssnapshot
install -s -m 755 sddscontrollaw %{buildroot}%{_bindir}/sddscontrollaw
install -s -m 755 sddsalarmlog %{buildroot}%{_bindir}/sddsalarmlog
install -s -m 755 BPS16monitor %{buildroot}%{_bindir}/BPS16monitor
install -s -m 755 toggle %{buildroot}%{_bindir}/toggle
install -s -m 755 sddslogger %{buildroot}%{_bindir}/sddslogger
install -s -m 755 sddsfeedforward %{buildroot}%{_bindir}/sddsfeedforward
install -s -m 755 sddscaramp %{buildroot}%{_bindir}/sddscaramp
install -s -m 755 sddscasr %{buildroot}%{_bindir}/sddscasr
install -s -m 755 sddscainfo %{buildroot}%{_bindir}/sddscainfo
install -s -m 755 sddspermissive %{buildroot}%{_bindir}/sddspermissive
install -s -m 755 sddspvacontrollaw %{buildroot}%{_bindir}/sddspvacontrollaw
install -s -m 755 sddspvasaverestore %{buildroot}%{_bindir}/sddspvasaverestore
install -s -m 755 sddspvtest %{buildroot}%{_bindir}/sddspvtest
install -s -m 755 sddsoptimize %{buildroot}%{_bindir}/sddsoptimize
install -s -m 755 sddslogonchange %{buildroot}%{_bindir}/sddslogonchange
install -s -m 755 sddsgencontrolbits %{buildroot}%{_bindir}/sddsgencontrolbits
install -s -m 755 sddsglitchlogger %{buildroot}%{_bindir}/sddsglitchlogger
install -s -m 755 sddspvalogger %{buildroot}%{_bindir}/sddspvalogger
install -s -m 755 sddspvaglitchlogger %{buildroot}%{_bindir}/sddspvaglitchlogger
install -s -m 755 sddswput %{buildroot}%{_bindir}/sddswput
install -s -m 755 sddswget %{buildroot}%{_bindir}/sddswget
install -s -m 755 logDaemon %{buildroot}%{_bindir}/logDaemon
install -s -m 755 logMessage %{buildroot}%{_bindir}/logMessage
install -s -m 755 testLogger %{buildroot}%{_bindir}/testLogger


install -s -m 755 sddsSoftIOC %{buildroot}%{_bindir}/sddsSoftIOC
install -s -m 755 sddsApplyDispersionOffset %{buildroot}%{_bindir}/sddsApplyDispersionOffset
install -s -m 755 sumSignalLifetime %{buildroot}%{_bindir}/sumSignalLifetime
%files

%{_bindir}/caRepeater
%{_bindir}/cawait
%{_bindir}/cavput
%{_bindir}/cavget
%{_bindir}/sddsvmonitor
%{_bindir}/sddsvexperiment
%{_bindir}/sddssynchlog
%{_bindir}/sddsstatmon
%{_bindir}/sddsmonitor
%{_bindir}/sddsexperiment
%{_bindir}/MV20image2sdds
%{_bindir}/squishPVs
%{_bindir}/sddswmonitor
%{_bindir}/sddssnapshot
%{_bindir}/sddscontrollaw
%{_bindir}/sddsalarmlog
%{_bindir}/BPS16monitor
%{_bindir}/toggle
%{_bindir}/sddslogger
%{_bindir}/sddsfeedforward
%{_bindir}/sddscaramp
%{_bindir}/sddscasr
%{_bindir}/sddscainfo
%{_bindir}/sddspermissive
%{_bindir}/sddspvacontrollaw
%{_bindir}/sddspvasaverestore
%{_bindir}/sddspvtest
%{_bindir}/sddsoptimize
%{_bindir}/sddslogonchange
%{_bindir}/sddsgencontrolbits
%{_bindir}/sddsglitchlogger
%{_bindir}/sddspvalogger
%{_bindir}/sddspvaglitchlogger
%{_bindir}/sddswput
%{_bindir}/sddswget
%{_bindir}/logDaemon
%{_bindir}/logMessage
%{_bindir}/testLogger
%{_bindir}/sddsSoftIOC
%{_bindir}/sddsApplyDispersionOffset
%{_bindir}/sumSignalLifetime
