// SPDX-License-Identifier: GPL-2.0-only
/*
 * SM-G955N Exynos8895 temperature monitoring.
 * Register layout and calibration follow Samsung's Exynos TMU driver.
 */
#include <linux/bitfield.h>
#include <linux/device.h>
#include <linux/hwmon.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/thermal.h>

#define TMU_SIZE	0x400
#define TMU_CONTROL	0x20
#define TMU_TEMP	0x40
#define TMU_CORE_EN	BIT(0)
#define TMU_TWO_POINT	BIT(23)
#define TMU_CODE	GENMASK(8, 0)
#define TMU_TRIM85	GENMASK(17, 9)
#define TMU_BIG_CHANNELS	0x3d
#define TMU_BIG_OFFSET	20000

struct g955n_tmu_channel {
	const char *label;
	unsigned int block;
	unsigned int sensor;
};

static const struct g955n_tmu_channel g955n_channels[] = {
	{ "big_cpu_0", 0, 0 },
	{ "little_cpu", 0, 1 },
	{ "big_cpu_2", 0, 2 },
	{ "big_cpu_3", 0, 3 },
	{ "big_cpu_4", 0, 4 },
	{ "big_cpu_5", 0, 5 },
	{ "gpu", 1, 0 },
	{ "isp_1", 1, 1 },
	{ "isp_2", 1, 2 },
};

struct g955n_tmu {
	void __iomem *base[2];
};

static struct device *g955n_tmu_device;

static umode_t g955n_tmu_visible(const void *data, enum hwmon_sensor_types type,
				 u32 attr, int channel)
{
	return 0444;
}

static int g955n_tmu_get_temperature(struct g955n_tmu *tmu, unsigned int channel,
				     int *value)
{
	const struct g955n_tmu_channel *input = &g955n_channels[channel];
	void __iomem *base = tmu->base[input->block];
	unsigned int sensor = input->sensor;
	unsigned int offset;
	unsigned int shift;
	u32 control;
	u32 trim;
	bool two_point;
	int code;
	int trim25;
	int trim85;
	int temperature;

	control = readl(base + TMU_CONTROL);
	if (!(control & TMU_CORE_EN) || control == U32_MAX)
		return -ENODATA;

	offset = sensor < 2 ? 0 : 4 * (1 + (sensor - 2) / 3);
	shift = 9 * (sensor < 2 ? sensor : (sensor - 2) % 3);
	code = (readl(base + TMU_TEMP + offset) >> shift) & TMU_CODE;
	two_point = readl(base) & TMU_TWO_POINT;
	trim = readl(base + sensor * sizeof(u32));
	trim25 = FIELD_GET(TMU_CODE, trim);
	trim85 = FIELD_GET(TMU_TRIM85, trim);

	if (!code || code == TMU_CODE || !trim25 ||
	    (two_point && trim85 <= trim25))
		return -ENODATA;

	temperature = (code - trim25) * (two_point ? 60000 : 1000);
	if (two_point)
		temperature /= trim85 - trim25;

	*value = temperature + 25000;
	return 0;
}

static int g955n_tmu_read(struct device *dev, enum hwmon_sensor_types type,
			  u32 attr, int channel, long *value)
{
	int temperature;
	int ret;

	ret = g955n_tmu_get_temperature(dev_get_drvdata(dev), channel,
					&temperature);
	if (!ret)
		*value = temperature;
	return ret;
}

static int g955n_tmu_read_string(struct device *dev, enum hwmon_sensor_types type,
				 u32 attr, int channel, const char **label)
{
	*label = g955n_channels[channel].label;
	return 0;
}

#define G955N_TEMP	(HWMON_T_INPUT | HWMON_T_LABEL)

static const struct hwmon_channel_info * const g955n_tmu_info[] = {
	HWMON_CHANNEL_INFO(temp, G955N_TEMP, G955N_TEMP, G955N_TEMP,
			   G955N_TEMP, G955N_TEMP, G955N_TEMP,
			   G955N_TEMP, G955N_TEMP, G955N_TEMP),
	NULL
};

static const struct hwmon_ops g955n_tmu_ops = {
	.is_visible = g955n_tmu_visible,
	.read = g955n_tmu_read,
	.read_string = g955n_tmu_read_string,
};

static const struct hwmon_chip_info g955n_tmu_chip = {
	.ops = &g955n_tmu_ops,
	.info = g955n_tmu_info,
};

static int g955n_tmu_big_temperature(struct thermal_zone_device *zone, int *value)
{
	struct g955n_tmu *tmu = thermal_zone_device_priv(zone);
	int highest = 0;
	int temperature;
	int ret;
	unsigned int channel;

	for (channel = 0; channel < ARRAY_SIZE(g955n_channels); channel++) {
		if (!(TMU_BIG_CHANNELS & BIT(channel)))
			continue;

		ret = g955n_tmu_get_temperature(tmu, channel, &temperature);
		if (ret)
			return ret;

		/* Samsung's balanced CPU reading weights sensor zero directly. */
		if (channel)
			temperature = max(temperature - TMU_BIG_OFFSET, 0);
		highest = max(highest, temperature);
	}
	*value = highest;
	return 0;
}

static int g955n_tmu_little_temperature(struct thermal_zone_device *zone, int *value)
{
	return g955n_tmu_get_temperature(thermal_zone_device_priv(zone), 1,
					 value);
}

static const struct thermal_zone_device_ops g955n_tmu_big_ops = {
	.get_temp = g955n_tmu_big_temperature,
};

static const struct thermal_zone_device_ops g955n_tmu_little_ops = {
	.get_temp = g955n_tmu_little_temperature,
};

static int g955n_tmu_register(struct device *dev, struct platform_device *pdev)
{
	static const struct resource blocks[] = {
		DEFINE_RES_MEM(0x10080000, TMU_SIZE),
		DEFINE_RES_MEM(0x10084000, TMU_SIZE),
	};
	struct thermal_zone_device *zone;
	struct g955n_tmu *tmu;
	struct device *hwmon;
	unsigned int index;

	tmu = devm_kzalloc(dev, sizeof(*tmu), GFP_KERNEL);
	if (!tmu)
		return -ENOMEM;

	for (index = 0; index < ARRAY_SIZE(blocks); index++) {
		struct resource legacy = blocks[index];
		struct resource *resource = &legacy;

		if (pdev) {
			resource = platform_get_resource(pdev, IORESOURCE_MEM, index);
			if (!resource || resource->start != legacy.start ||
			    resource_size(resource) != resource_size(&legacy))
				return -EINVAL;
		}
		tmu->base[index] = devm_ioremap_resource(dev, resource);
		if (IS_ERR(tmu->base[index]))
			return PTR_ERR(tmu->base[index]);
	}

	if (pdev && IS_ENABLED(CONFIG_THERMAL_OF)) {
		zone = devm_thermal_of_zone_register(dev, 0, tmu,
						    &g955n_tmu_big_ops);
		if (IS_ERR(zone))
			return dev_err_probe(dev, PTR_ERR(zone),
					     "cannot register the big CPU thermal zone\n");

		zone = devm_thermal_of_zone_register(dev, 1, tmu,
						    &g955n_tmu_little_ops);
		if (IS_ERR(zone))
			return dev_err_probe(dev, PTR_ERR(zone),
					     "cannot register the little CPU thermal zone\n");
	}

	hwmon = devm_hwmon_device_register_with_info(dev, "g955n_tmu", tmu,
						   &g955n_tmu_chip, NULL);
	return PTR_ERR_OR_ZERO(hwmon);
}

static int g955n_tmu_probe(struct platform_device *pdev)
{
	return g955n_tmu_register(&pdev->dev, pdev);
}

static const struct of_device_id g955n_tmu_of_match[] = {
	{ .compatible = "samsung,exynos8895-g955n-tmu" },
	{ }
};
MODULE_DEVICE_TABLE(of, g955n_tmu_of_match);

static struct platform_driver g955n_tmu_driver = {
	.probe = g955n_tmu_probe,
	.driver = {
		.name = "g955n-tmu",
		.of_match_table = g955n_tmu_of_match,
	},
};

static int __init g955n_tmu_init(void)
{
	struct device_node *node;
	struct device *dev;
	bool has_tmu;
	int ret;

	if (!of_machine_is_compatible("samsung,dream2lteks"))
		return -ENODEV;

	node = of_find_matching_node(NULL, g955n_tmu_of_match);
	has_tmu = of_device_is_available(node);
	of_node_put(node);
	if (has_tmu)
		return platform_driver_register(&g955n_tmu_driver);

	/* Existing BOOT images expose hwmon without a TMU node. */
	dev = root_device_register("g955n-tmu");
	if (IS_ERR(dev))
		return PTR_ERR(dev);

	ret = g955n_tmu_register(dev, NULL);
	if (ret) {
		root_device_unregister(dev);
		return ret;
	}

	g955n_tmu_device = dev;
	return 0;
}
module_init(g955n_tmu_init);

static void __exit g955n_tmu_exit(void)
{
	if (g955n_tmu_device)
		root_device_unregister(g955n_tmu_device);
	else
		platform_driver_unregister(&g955n_tmu_driver);
}
module_exit(g955n_tmu_exit);

MODULE_DESCRIPTION("SM-G955N Exynos8895 temperature monitor");
MODULE_LICENSE("GPL");
