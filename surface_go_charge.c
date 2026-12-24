// SPDX-License-Identifier: GPL-2.0
/*
 * Charge thresholds for the Microsoft Surface Go (1824).
 *
 * The Surface Go's ITE embedded controller has an undocumented charge window
 * that Windows never exposes. It is driven through the EC's second host
 * channel (ITE PMC2: command byte to port 0x6C, data byte to port 0x68):
 *
 *   0x23 <pct>  START threshold, EC RAM 0x301 (0..100)
 *   0x24 <pct>  END threshold,   EC RAM 0x302 (0..100)
 *
 * START == END == 100 disables the window. Otherwise, every policy pass the
 * EC compares its state of charge (EC RAM 0x3AB) against the window:
 *
 *   SoC <= START          -> charge
 *   START < SoC <= END    -> hold (run from AC, battery idle)
 *   SoC > END             -> run from the battery even with AC present
 *
 * The UEFI "Battery Limit" option is the same mechanism with 50 hard-coded.
 * EC RAM is also mapped read-only-for-us at 0xFE708000 (ITE H2RAM window),
 * which is how the current window and SoC are read back.
 *
 * Because the EC stops charging as soon as SoC > START, a start/end pair with
 * hysteresis needs the EC's START moved: END-1 while charging up, the user's
 * start once END has been reached. A slow poll of the EC's SoC does that.
 */

#include <linux/delay.h>
#include <linux/devm-helpers.h>
#include <linux/dmi.h>
#include <linux/io.h>
#include <linux/ioport.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/workqueue.h>
#include <acpi/battery.h>

#define DRV_NAME		"surface_go_charge"

#define EC_DATA_PORT		0x68
#define EC_CMD_PORT		0x6c
#define EC_STS_OBF		BIT(0)
#define EC_STS_IBF		BIT(1)

#define EC_CMD_START		0x23
#define EC_CMD_END		0x24

#define EC_RAM_BASE		0xfe708000
#define EC_RAM_SIZE		0x1000
#define EC_RAM_START		0x301
#define EC_RAM_END		0x302
#define EC_RAM_SOC		0x3ab

#define POLL_INTERVAL		(30 * HZ)

struct sgc_priv {
	struct device *dev;
	void __iomem *ec_ram;
	struct mutex lock;		/* EC channel + state below */
	struct delayed_work poll;
	struct acpi_battery_hook hook;

	int start;			/* user-visible thresholds */
	int end;
	int behaviour;
	bool charging_up;		/* EC START currently END-1 */
};

static int ec_wait(u8 mask, u8 want)
{
	int i;

	for (i = 0; i < 1000; i++) {
		if ((inb(EC_CMD_PORT) & mask) == want)
			return 0;
		usleep_range(100, 200);
	}
	return -ETIMEDOUT;
}

static int ec_write(struct sgc_priv *priv, u8 cmd, u8 data)
{
	int i, ret;

	lockdep_assert_held(&priv->lock);

	/* Drop stale output, like the firmware's own driver does. */
	for (i = 0; i < 16 && (inb(EC_CMD_PORT) & EC_STS_OBF); i++)
		inb(EC_DATA_PORT);

	ret = ec_wait(EC_STS_IBF, 0);
	if (ret)
		goto err;
	outb(cmd, EC_CMD_PORT);
	ret = ec_wait(EC_STS_IBF, 0);
	if (ret)
		goto err;
	outb(data, EC_DATA_PORT);
	ret = ec_wait(EC_STS_IBF, 0);
	if (ret)
		goto err;
	return 0;
err:
	dev_err(priv->dev, "EC command 0x%02x timed out\n", cmd);
	return ret;
}

static u8 ec_ram(struct sgc_priv *priv, unsigned int off)
{
	return readb(priv->ec_ram + off);
}

/* Push the EC window that implements the current user settings. */
static int sgc_apply(struct sgc_priv *priv)
{
	u8 soc = ec_ram(priv, EC_RAM_SOC);
	int ec_start, ec_end, ret;

	lockdep_assert_held(&priv->lock);

	switch (priv->behaviour) {
	case POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE:
		ec_start = 0;
		ec_end = 100;
		break;
	case POWER_SUPPLY_CHARGE_BEHAVIOUR_FORCE_DISCHARGE:
		ec_start = 0;
		ec_end = 0;
		break;
	default:
		if (priv->end >= 100 && priv->start >= 100) {
			ec_start = 100;
			ec_end = 100;
			break;
		}
		ec_end = priv->end;
		if (soc >= priv->end)
			priv->charging_up = false;
		else if (soc <= priv->start)
			priv->charging_up = true;
		ec_start = priv->charging_up ? priv->end - 1
					     : min(priv->start, priv->end - 1);
		break;
	}

	if (ec_ram(priv, EC_RAM_START) != ec_start) {
		ret = ec_write(priv, EC_CMD_START, ec_start);
		if (ret)
			return ret;
	}
	if (ec_ram(priv, EC_RAM_END) != ec_end) {
		ret = ec_write(priv, EC_CMD_END, ec_end);
		if (ret)
			return ret;
	}
	return 0;
}

static void sgc_poll(struct work_struct *work)
{
	struct sgc_priv *priv = container_of(work, struct sgc_priv, poll.work);

	mutex_lock(&priv->lock);
	sgc_apply(priv);
	mutex_unlock(&priv->lock);
	schedule_delayed_work(&priv->poll, POLL_INTERVAL);
}

static const enum power_supply_property sgc_props[] = {
	POWER_SUPPLY_PROP_CHARGE_CONTROL_START_THRESHOLD,
	POWER_SUPPLY_PROP_CHARGE_CONTROL_END_THRESHOLD,
	POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR,
};

static int sgc_get_property(struct power_supply *psy,
			    const struct power_supply_ext *ext, void *data,
			    enum power_supply_property psp,
			    union power_supply_propval *val)
{
	struct sgc_priv *priv = data;

	mutex_lock(&priv->lock);
	switch (psp) {
	case POWER_SUPPLY_PROP_CHARGE_CONTROL_START_THRESHOLD:
		val->intval = priv->start;
		break;
	case POWER_SUPPLY_PROP_CHARGE_CONTROL_END_THRESHOLD:
		val->intval = priv->end;
		break;
	case POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR:
		val->intval = priv->behaviour;
		break;
	default:
		mutex_unlock(&priv->lock);
		return -EINVAL;
	}
	mutex_unlock(&priv->lock);
	return 0;
}

static int sgc_set_property(struct power_supply *psy,
			    const struct power_supply_ext *ext, void *data,
			    enum power_supply_property psp,
			    const union power_supply_propval *val)
{
	struct sgc_priv *priv = data;
	int ret;

	mutex_lock(&priv->lock);
	switch (psp) {
	case POWER_SUPPLY_PROP_CHARGE_CONTROL_START_THRESHOLD:
		if (val->intval < 0 || val->intval > 100) {
			ret = -EINVAL;
			goto out;
		}
		priv->start = val->intval;
		break;
	case POWER_SUPPLY_PROP_CHARGE_CONTROL_END_THRESHOLD:
		if (val->intval < 1 || val->intval > 100) {
			ret = -EINVAL;
			goto out;
		}
		priv->end = val->intval;
		break;
	case POWER_SUPPLY_PROP_CHARGE_BEHAVIOUR:
		priv->behaviour = val->intval;
		break;
	default:
		ret = -EINVAL;
		goto out;
	}
	/* Re-evaluate the phase from scratch with the new window. */
	priv->charging_up = ec_ram(priv, EC_RAM_SOC) < priv->end;
	ret = sgc_apply(priv);
out:
	mutex_unlock(&priv->lock);
	return ret;
}

static int sgc_property_is_writeable(struct power_supply *psy,
				     const struct power_supply_ext *ext,
				     void *data, enum power_supply_property psp)
{
	return true;
}

static const struct power_supply_ext sgc_ext = {
	.name			= DRV_NAME,
	.properties		= sgc_props,
	.num_properties		= ARRAY_SIZE(sgc_props),
	.charge_behaviours	= BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO) |
				  BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE) |
				  BIT(POWER_SUPPLY_CHARGE_BEHAVIOUR_FORCE_DISCHARGE),
	.get_property		= sgc_get_property,
	.set_property		= sgc_set_property,
	.property_is_writeable	= sgc_property_is_writeable,
};

static int sgc_add_battery(struct power_supply *battery,
			   struct acpi_battery_hook *hook)
{
	struct sgc_priv *priv = container_of(hook, struct sgc_priv, hook);

	return power_supply_register_extension(battery, &sgc_ext, priv->dev, priv);
}

static int sgc_remove_battery(struct power_supply *battery,
			      struct acpi_battery_hook *hook)
{
	power_supply_unregister_extension(battery, &sgc_ext);
	return 0;
}

/*
 * Recover the user's window from the EC, which keeps it across warm reboots.
 * While charging up the EC holds END-1, so the original start is not
 * recoverable then; report END-1 until userspace sets it again.
 */
static void sgc_read_state(struct sgc_priv *priv)
{
	u8 ec_start = ec_ram(priv, EC_RAM_START);
	u8 ec_end = ec_ram(priv, EC_RAM_END);

	priv->behaviour = POWER_SUPPLY_CHARGE_BEHAVIOUR_AUTO;
	if (ec_start == 0 && ec_end == 0) {
		priv->behaviour = POWER_SUPPLY_CHARGE_BEHAVIOUR_FORCE_DISCHARGE;
		ec_start = ec_end = 100;
	} else if (ec_start == 0 && ec_end == 100) {
		priv->behaviour = POWER_SUPPLY_CHARGE_BEHAVIOUR_INHIBIT_CHARGE;
		ec_start = 100;
	}
	priv->end = clamp_t(int, ec_end, 1, 100);
	priv->start = min_t(int, ec_start, 100);
	priv->charging_up = ec_start == ec_end - 1;
}

static int sgc_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct sgc_priv *priv;
	int ret;

	priv = devm_kzalloc(dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;
	priv->dev = dev;

	ret = devm_mutex_init(dev, &priv->lock);
	if (ret)
		return ret;

	if (!devm_request_region(dev, EC_DATA_PORT, 1, DRV_NAME) ||
	    !devm_request_region(dev, EC_CMD_PORT, 1, DRV_NAME))
		return dev_err_probe(dev, -EBUSY, "EC ports in use\n");

	priv->ec_ram = devm_ioremap(dev, EC_RAM_BASE, EC_RAM_SIZE);
	if (!priv->ec_ram)
		return -ENOMEM;

	sgc_read_state(priv);
	dev_info(dev, "EC window start=%u end=%u, SoC %u%%\n",
		 ec_ram(priv, EC_RAM_START), ec_ram(priv, EC_RAM_END),
		 ec_ram(priv, EC_RAM_SOC));

	ret = devm_delayed_work_autocancel(dev, &priv->poll, sgc_poll);
	if (ret)
		return ret;

	priv->hook.name = "Surface Go charge control";
	priv->hook.add_battery = sgc_add_battery;
	priv->hook.remove_battery = sgc_remove_battery;
	ret = devm_battery_hook_register(dev, &priv->hook);
	if (ret)
		return ret;

	schedule_delayed_work(&priv->poll, 0);
	return 0;
}

static struct platform_driver sgc_driver = {
	.driver = {
		.name = DRV_NAME,
	},
};

static const struct dmi_system_id sgc_dmi_table[] = {
	{
		.matches = {
			DMI_EXACT_MATCH(DMI_SYS_VENDOR, "Microsoft Corporation"),
			DMI_EXACT_MATCH(DMI_PRODUCT_NAME, "Surface Go"),
		},
	},
	{ }
};
MODULE_DEVICE_TABLE(dmi, sgc_dmi_table);

static struct platform_device *sgc_pdev;

static int __init sgc_init(void)
{
	if (!dmi_check_system(sgc_dmi_table))
		return -ENODEV;

	sgc_pdev = platform_create_bundle(&sgc_driver, sgc_probe, NULL, 0, NULL, 0);
	return PTR_ERR_OR_ZERO(sgc_pdev);
}

static void __exit sgc_exit(void)
{
	platform_device_unregister(sgc_pdev);
	platform_driver_unregister(&sgc_driver);
}

module_init(sgc_init);
module_exit(sgc_exit);

MODULE_DESCRIPTION("Microsoft Surface Go (1824) EC charge thresholds");
MODULE_LICENSE("GPL");
