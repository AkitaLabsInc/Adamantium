/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Disposable guest only. Fail one real device_suspend call after a sibling
 * has suspended, so bus_generic_suspend must resume that sibling on error.
 */
#include <sys/param.h>
#include <sys/systm.h>
#include <sys/bus.h>
#include <sys/kernel.h>
#include <sys/module.h>
#include <sys/sysctl.h>

static int armed;
static int resumed;
SYSCTL_INT(_debug, OID_AUTO, s3veto_arm, CTLFLAG_RW, &armed, 0,
    "Reject the next device suspend");
SYSCTL_INT(_debug, OID_AUTO, s3veto_resumes, CTLFLAG_RD, &resumed, 0,
    "Resumes of the witness device");

static void
s3veto_identify(driver_t *driver, device_t parent)
{
	int i;

	/* Children suspend in reverse order. Unit 1 is the witness. */
	for (i = 0; i <= 1; i++)
		if (device_find_child(parent, "s3veto", i) == NULL)
			BUS_ADD_CHILD(parent, 1000 + i, "s3veto", i);
}

static int
s3veto_probe(device_t dev)
{

	device_set_desc(dev, "S3 rollback test");
	return (BUS_PROBE_NOWILDCARD);
}

static int
s3veto_attach(device_t dev)
{

	return (0);
}

static int
s3veto_suspend(device_t dev)
{

	if (device_get_unit(dev) == 0 && armed != 0) {
		armed = 0;
		device_printf(dev, "refusing test suspend\n");
		return (EBUSY);
	}
	return (0);
}

static int
s3veto_resume(device_t dev)
{

	if (device_get_unit(dev) == 1)
		resumed++;
	return (0);
}

static device_method_t s3veto_methods[] = {
	DEVMETHOD(device_identify,	s3veto_identify),
	DEVMETHOD(device_probe,		s3veto_probe),
	DEVMETHOD(device_attach,	s3veto_attach),
	DEVMETHOD(device_detach,	bus_generic_detach),
	DEVMETHOD(device_suspend,	s3veto_suspend),
	DEVMETHOD(device_resume,	s3veto_resume),
	DEVMETHOD_END
};

static driver_t s3veto_driver = {
	"s3veto", s3veto_methods, 0
};

DRIVER_MODULE(s3veto, nexus, s3veto_driver, 0, 0);
MODULE_VERSION(s3veto, 1);
