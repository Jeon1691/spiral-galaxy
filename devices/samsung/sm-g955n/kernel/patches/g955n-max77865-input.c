// SPDX-License-Identifier: GPL-2.0-only
/* Report MAX77865 input presence/status, maintain WDT keepalive, and expose safe charge-pause control. */
#include <linux/bitops.h>
#include <linux/device.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/power_supply.h>
#include <linux/slab.h>
#include <linux/sysfs.h>
#include <linux/workqueue.h>

#define MAX77865_INT_OK		0xb2
#define MAX77865_WCIN_OK	BIT(5)
#define MAX77865_CHGIN_OK	BIT(6)
#define MAX77865_DETAILS_01	0xb4
#define MAX77865_CHG_DETAILS	GENMASK(3, 0)
#define MAX77865_CNFG_00	0xb7
#define MAX77865_MODE_CHG	BIT(0)
#define MAX77865_MODE_BUCK	BIT(2)
#define MAX77865_WDTEN		BIT(4)
#define MAX77865_CNFG_06	0xbd
#define MAX77865_WDTCLR		BIT(0)
#define MAX77865_POLL_INTERVAL	5000

struct g955n_charger_inputs {
	struct i2c_client *client;
	struct power_supply *wired;
	struct power_supply *wireless;
	struct delayed_work poll;
	struct mutex lock;
	int online;
	int status;
	int details01;
	int cnfg00;
	u64 wdt_kicks;
};

static char *max77865_supplied_to[] = { "max77865-battery" };

static enum power_supply_property max77865_input_properties[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_STATUS,
};

static int max77865_input_get_property(struct power_supply *psy,
				       enum power_supply_property prop,
				       union power_supply_propval *val)
{
	struct g955n_charger_inputs *inputs = power_supply_get_drvdata(psy);
	int state = READ_ONCE(inputs->online);
	int input = psy->desc->type == POWER_SUPPLY_TYPE_USB ?
		    MAX77865_CHGIN_OK : MAX77865_WCIN_OK;

	if (state < 0)
		return state;

	switch (prop) {
	case POWER_SUPPLY_PROP_ONLINE:
		val->intval = !!(state & input);
		return 0;
	case POWER_SUPPLY_PROP_STATUS:
		/* The wired and wireless inputs share one charge controller. */
		if (state && !(state & input))
			return -ENODATA;
		val->intval = READ_ONCE(inputs->status);
		return 0;
	default:
		return -EINVAL;
	}
}

static const struct power_supply_desc max77865_wired_desc = {
	.name = "max77865-wired",
	.type = POWER_SUPPLY_TYPE_USB,
	.properties = max77865_input_properties,
	.num_properties = ARRAY_SIZE(max77865_input_properties),
	.get_property = max77865_input_get_property,
};

static const struct power_supply_desc max77865_wireless_desc = {
	.name = "max77865-wireless",
	.type = POWER_SUPPLY_TYPE_WIRELESS,
	.properties = max77865_input_properties,
	.num_properties = ARRAY_SIZE(max77865_input_properties),
	.get_property = max77865_input_get_property,
};

static int max77865_read_inputs(struct i2c_client *client)
{
	int value = i2c_smbus_read_byte_data(client, MAX77865_INT_OK);

	return value < 0 ? value : value & (MAX77865_CHGIN_OK | MAX77865_WCIN_OK);
}

static int max77865_read_charge_status(struct g955n_charger_inputs *inputs)
{
	int details = i2c_smbus_read_byte_data(inputs->client, MAX77865_DETAILS_01);

	WRITE_ONCE(inputs->details01, details);
	if (details < 0)
		return POWER_SUPPLY_STATUS_UNKNOWN;
	switch (details & MAX77865_CHG_DETAILS) {
	case 0x0:
	case 0x1:
	case 0x2:
		return POWER_SUPPLY_STATUS_CHARGING;
	case 0x3:
	case 0x4:
		return POWER_SUPPLY_STATUS_FULL;
	case 0x5:
	case 0x6:
	case 0x7:
		return POWER_SUPPLY_STATUS_NOT_CHARGING;
	case 0x8:
	case 0xa:
	case 0xb:
		return POWER_SUPPLY_STATUS_DISCHARGING;
	default:
		return POWER_SUPPLY_STATUS_UNKNOWN;
	}
}

/*
 * Kick the MAX77865 hardware charger watchdog (WDTCLR in CNFG_06) without
 * altering charge current, float voltage, input limits, or mode settings.
 * Prevents the ~80s hardware watchdog from terminating bootloader-configured
 * charging while an input source is online.
 */
static void max77865_kick_wdt_if_enabled(struct g955n_charger_inputs *inputs,
					 int online)
{
	int cnfg00;
	int cnfg06;
	int ret;

	cnfg00 = i2c_smbus_read_byte_data(inputs->client, MAX77865_CNFG_00);
	WRITE_ONCE(inputs->cnfg00, cnfg00);
	if (online <= 0 || cnfg00 < 0 || !(cnfg00 & MAX77865_WDTEN))
		return;

	cnfg06 = i2c_smbus_read_byte_data(inputs->client, MAX77865_CNFG_06);
	if (cnfg06 < 0)
		return;

	ret = i2c_smbus_write_byte_data(inputs->client, MAX77865_CNFG_06,
					(u8)(cnfg06 | MAX77865_WDTCLR));
	if (ret == 0)
		WRITE_ONCE(inputs->wdt_kicks, READ_ONCE(inputs->wdt_kicks) + 1);
}

/*
 * Safely toggle battery charging (CHG bit in CNFG_00) while ALWAYS keeping
 * the BUCK converter bit (BIT(2)) enabled so external USB power continues
 * supplying the system rail directly without battery drain or brownout
 * (e.g. 0x15 <-> 0x14).
 */
static int max77865_set_charging_enabled(struct g955n_charger_inputs *inputs,
					 bool enable)
{
	int cnfg00;
	int new_val;
	int ret;
	int status;

	mutex_lock(&inputs->lock);
	cnfg00 = i2c_smbus_read_byte_data(inputs->client, MAX77865_CNFG_00);
	if (cnfg00 < 0) {
		mutex_unlock(&inputs->lock);
		return cnfg00;
	}

	if (enable)
		new_val = (cnfg00 | MAX77865_MODE_BUCK | MAX77865_MODE_CHG) & 0xff;
	else
		new_val = ((cnfg00 & ~MAX77865_MODE_CHG) | MAX77865_MODE_BUCK) & 0xff;

	ret = i2c_smbus_write_byte_data(inputs->client, MAX77865_CNFG_00, (u8)new_val);
	if (ret == 0) {
		cnfg00 = i2c_smbus_read_byte_data(inputs->client, MAX77865_CNFG_00);
		if (cnfg00 >= 0)
			WRITE_ONCE(inputs->cnfg00, cnfg00);
		status = max77865_read_charge_status(inputs);
		WRITE_ONCE(inputs->status, status);
	}
	mutex_unlock(&inputs->lock);

	if (ret == 0) {
		if (inputs->wired)
			power_supply_changed(inputs->wired);
		if (inputs->wireless)
			power_supply_changed(inputs->wireless);
	}
	return ret;
}

static ssize_t psy_charging_enabled_show(struct device *dev,
					 struct device_attribute *attr, char *buf)
{
	struct g955n_charger_inputs *inputs = power_supply_get_drvdata(to_power_supply(dev));
	int val;

	mutex_lock(&inputs->lock);
	val = i2c_smbus_read_byte_data(inputs->client, MAX77865_CNFG_00);
	if (val >= 0)
		WRITE_ONCE(inputs->cnfg00, val);
	mutex_unlock(&inputs->lock);

	if (val < 0)
		return val;
	return sysfs_emit(buf, "%d\n", !!(val & MAX77865_MODE_CHG));
}

static ssize_t psy_charging_enabled_store(struct device *dev,
					  struct device_attribute *attr,
					  const char *buf, size_t count)
{
	struct g955n_charger_inputs *inputs = power_supply_get_drvdata(to_power_supply(dev));
	bool enable;
	int ret;

	ret = kstrtobool(buf, &enable);
	if (ret)
		return ret;
	ret = max77865_set_charging_enabled(inputs, enable);
	return ret ? ret : count;
}

static struct device_attribute dev_attr_psy_charging_enabled =
	__ATTR(charging_enabled, 0644, psy_charging_enabled_show, psy_charging_enabled_store);

static struct attribute *max77865_wired_psy_attrs[] = {
	&dev_attr_psy_charging_enabled.attr,
	NULL,
};

static const struct attribute_group max77865_wired_psy_group = {
	.attrs = max77865_wired_psy_attrs,
};

static const struct attribute_group *max77865_wired_psy_groups[] = {
	&max77865_wired_psy_group,
	NULL,
};

static ssize_t chg_details_raw_show(struct device *dev,
				    struct device_attribute *attr, char *buf)
{
	struct g955n_charger_inputs *inputs = i2c_get_clientdata(to_i2c_client(dev));
	int val = READ_ONCE(inputs->details01);

	if (val < 0)
		return val;
	return sysfs_emit(buf, "0x%02x\n", val & 0xff);
}
static DEVICE_ATTR_RO(chg_details_raw);

static ssize_t chg_cnfg00_raw_show(struct device *dev,
				   struct device_attribute *attr, char *buf)
{
	struct g955n_charger_inputs *inputs = i2c_get_clientdata(to_i2c_client(dev));
	int val = READ_ONCE(inputs->cnfg00);

	if (val < 0)
		return val;
	return sysfs_emit(buf, "0x%02x\n", val & 0xff);
}
static DEVICE_ATTR_RO(chg_cnfg00_raw);

static ssize_t wdt_kicks_show(struct device *dev,
			      struct device_attribute *attr, char *buf)
{
	struct g955n_charger_inputs *inputs = i2c_get_clientdata(to_i2c_client(dev));

	return sysfs_emit(buf, "%llu\n", READ_ONCE(inputs->wdt_kicks));
}
static DEVICE_ATTR_RO(wdt_kicks);

static struct attribute *max77865_input_attrs[] = {
	&dev_attr_chg_details_raw.attr,
	&dev_attr_chg_cnfg00_raw.attr,
	&dev_attr_wdt_kicks.attr,
	NULL,
};
static const struct attribute_group max77865_input_group = {
	.attrs = max77865_input_attrs,
};

static void max77865_poll_inputs(struct work_struct *work)
{
	struct g955n_charger_inputs *inputs =
		container_of(to_delayed_work(work), struct g955n_charger_inputs, poll);
	int value;
	int old;
	int status;

	mutex_lock(&inputs->lock);
	value = max77865_read_inputs(inputs->client);
	old = READ_ONCE(inputs->online);
	max77865_kick_wdt_if_enabled(inputs, value);
	status = max77865_read_charge_status(inputs);
	mutex_unlock(&inputs->lock);

	if (old != value || READ_ONCE(inputs->status) != status) {
		WRITE_ONCE(inputs->online, value);
		WRITE_ONCE(inputs->status, status);
		power_supply_changed(inputs->wired);
		power_supply_changed(inputs->wireless);
	}
	queue_delayed_work(system_freezable_wq, &inputs->poll,
			   msecs_to_jiffies(MAX77865_POLL_INTERVAL));
}

static void max77865_stop_input_poll(void *data)
{
	struct g955n_charger_inputs *inputs = data;

	cancel_delayed_work_sync(&inputs->poll);
}

static void max77865_charger_shutdown(struct i2c_client *client)
{
	struct g955n_charger_inputs *inputs = i2c_get_clientdata(client);

	if (!inputs)
		return;
	cancel_delayed_work_sync(&inputs->poll);
	/* Restore normal charging on shutdown so offline charging works normally. */
	max77865_set_charging_enabled(inputs, true);
}

static int max77865_charger_probe(struct i2c_client *client)
{
	struct power_supply_config wired_config = {
		.supplied_to = max77865_supplied_to,
		.num_supplicants = ARRAY_SIZE(max77865_supplied_to),
		.attr_grp = max77865_wired_psy_groups,
	};
	struct power_supply_config wireless_config = {
		.supplied_to = max77865_supplied_to,
		.num_supplicants = ARRAY_SIZE(max77865_supplied_to),
	};
	struct g955n_charger_inputs *inputs;
	int ret;

	if (!of_machine_is_compatible("samsung,dream2lteks") || client->addr != 0x69)
		return -ENODEV;
	if (!i2c_check_functionality(client->adapter, I2C_FUNC_SMBUS_BYTE_DATA))
		return -EOPNOTSUPP;

	inputs = devm_kzalloc(&client->dev, sizeof(*inputs), GFP_KERNEL);
	if (!inputs)
		return -ENOMEM;

	mutex_init(&inputs->lock);
	inputs->client = client;
	inputs->details01 = -ENODATA;
	inputs->cnfg00 = -ENODATA;
	ret = max77865_read_inputs(client);
	if (ret < 0)
		return dev_err_probe(&client->dev, ret, "cannot read charger inputs\n");
	inputs->online = ret;
	max77865_kick_wdt_if_enabled(inputs, inputs->online);
	inputs->status = max77865_read_charge_status(inputs);
	i2c_set_clientdata(client, inputs);
	wired_config.drv_data = inputs;
	wireless_config.drv_data = inputs;

	inputs->wired = devm_power_supply_register(&client->dev, &max77865_wired_desc,
						   &wired_config);
	if (IS_ERR(inputs->wired))
		return PTR_ERR(inputs->wired);

	inputs->wireless = devm_power_supply_register(&client->dev, &max77865_wireless_desc,
						      &wireless_config);
	if (IS_ERR(inputs->wireless))
		return PTR_ERR(inputs->wireless);

	ret = devm_device_add_group(&client->dev, &max77865_input_group);
	if (ret)
		return ret;

	INIT_DEFERRABLE_WORK(&inputs->poll, max77865_poll_inputs);
	ret = devm_add_action_or_reset(&client->dev, max77865_stop_input_poll, inputs);
	if (ret)
		return ret;
	queue_delayed_work(system_freezable_wq, &inputs->poll,
			   msecs_to_jiffies(MAX77865_POLL_INTERVAL));
	return 0;
}

static const struct of_device_id max77865_input_of_match[] = {
	{ .compatible = "maxim,max77865-charger-inputs" },
	{ }
};
MODULE_DEVICE_TABLE(of, max77865_input_of_match);

static const struct i2c_device_id max77865_input_ids[] = {
	{ "g955n-charger-input" },
	{ }
};
MODULE_DEVICE_TABLE(i2c, max77865_input_ids);

static struct i2c_driver max77865_input_driver = {
	.driver = {
		.name = "g955n-max77865-input",
		.of_match_table = max77865_input_of_match,
	},
	.probe = max77865_charger_probe,
	.shutdown = max77865_charger_shutdown,
	.id_table = max77865_input_ids,
};
module_i2c_driver(max77865_input_driver);

MODULE_DESCRIPTION("SM-G955N MAX77865 charger telemetry, WDT keepalive, and charge-pause control");
MODULE_LICENSE("GPL");
