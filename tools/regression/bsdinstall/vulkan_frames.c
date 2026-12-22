/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Exercise identical Vulkan commands on FreeBSD, Linux and Windows.
 * No window-system dependency or precompiled shaders.
 */
#ifdef _WIN32
#include <windows.h>
#else
#include <err.h>
#endif
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <vulkan/vulkan.h>

#ifdef _WIN32
#define errx(code, ...) do {						\
	fprintf(stderr, __VA_ARGS__);					\
	fputc('\n', stderr);						\
	exit(code);							\
} while (0)
#define err(code, msg) errx(code, "%s failed", msg)
#endif

#define WIDTH 640
#define HEIGHT 360
#define COUNT 32
#define BYTES (WIDTH * HEIGHT * 4)
#define CHECK(expr) do {						\
	VkResult rc = (expr);						\
	if (rc != VK_SUCCESS)						\
		errx(1, "%s returned %d", #expr, rc);			\
} while (0)

static VkDeviceMemory
allocate(VkDevice dev, VkPhysicalDevice gpu, VkMemoryRequirements req,
    VkMemoryPropertyFlags flags)
{
	VkPhysicalDeviceMemoryProperties props;
	VkDeviceMemory mem;
	VkMemoryAllocateInfo info = {
		.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
		.allocationSize = req.size,
	};

	vkGetPhysicalDeviceMemoryProperties(gpu, &props);
	for (uint32_t i = 0; i < props.memoryTypeCount; i++) {
		if ((req.memoryTypeBits & (1U << i)) == 0 ||
		    (props.memoryTypes[i].propertyFlags & flags) != flags)
			continue;
		info.memoryTypeIndex = i;
		CHECK(vkAllocateMemory(dev, &info, NULL, &mem));
		return (mem);
	}
	errx(1, "no matching device memory");
}

static uint64_t
now(void)
{
#ifdef _WIN32
	LARGE_INTEGER t, freq;

	if (!QueryPerformanceFrequency(&freq) || !QueryPerformanceCounter(&t))
		errx(1, "performance counter unavailable");
	return (t.QuadPart / freq.QuadPart * 1000000000ULL +
	    t.QuadPart % freq.QuadPart * 1000000000ULL / freq.QuadPart);
#else
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) == -1)
		err(1, "clock_gettime");
	return (ts.tv_sec * 1000000000ULL + ts.tv_nsec);
#endif
}

static int
compare(const void *a, const void *b)
{
	uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;

	return ((x > y) - (x < y));
}

static void
exercise(VkPhysicalDevice gpu, const char *required)
{
	VkPhysicalDeviceProperties props;
	VkQueueFamilyProperties *queues;
	VkMemoryRequirements req;
	VkDevice dev;
	VkQueue queue;
	VkImage image;
	VkBuffer buffer;
	VkDeviceMemory device_mem, host_mem;
	VkCommandPool pool;
	VkCommandBuffer cmd;
	VkFence fence;
	uint32_t n, family;
	uint64_t times[COUNT], start;
	void *mapped;
	const float priority = 1.0f;

	vkGetPhysicalDeviceProperties(gpu, &props);
	printf("VULKAN_DEVICE type=%u vendor=%04x device=%04x driver=%u api=%u.%u.%u name=%s\n",
	    props.deviceType, props.vendorID, props.deviceID, props.driverVersion,
	    VK_VERSION_MAJOR(props.apiVersion), VK_VERSION_MINOR(props.apiVersion),
	    VK_VERSION_PATCH(props.apiVersion), props.deviceName);
	if (required != NULL && (props.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU ||
	    strstr(props.deviceName, required) == NULL))
		errx(1, "expected a non-CPU device matching %s", required);
	vkGetPhysicalDeviceQueueFamilyProperties(gpu, &n, NULL);
	if ((queues = calloc(n, sizeof(*queues))) == NULL)
		err(1, "calloc");
	vkGetPhysicalDeviceQueueFamilyProperties(gpu, &n, queues);
	for (family = 0; family < n; family++)
		if (queues[family].queueFlags & VK_QUEUE_GRAPHICS_BIT)
			break;
	free(queues);
	if (family == n)
		errx(1, "no graphics queue");

	VkDeviceQueueCreateInfo qci = {
		.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
		.queueFamilyIndex = family, .queueCount = 1, .pQueuePriorities = &priority,
	};
	VkDeviceCreateInfo di = {
		.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
		.queueCreateInfoCount = 1, .pQueueCreateInfos = &qci,
	};
	CHECK(vkCreateDevice(gpu, &di, NULL, &dev));
	vkGetDeviceQueue(dev, family, 0, &queue);
	VkImageCreateInfo ii = {
		.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
		.imageType = VK_IMAGE_TYPE_2D, .format = VK_FORMAT_R8G8B8A8_UNORM,
		.extent = {WIDTH, HEIGHT, 1}, .mipLevels = 1, .arrayLayers = 1,
		.samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
		.usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
	};
	CHECK(vkCreateImage(dev, &ii, NULL, &image));
	vkGetImageMemoryRequirements(dev, image, &req);
	device_mem = allocate(dev, gpu, req, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
	CHECK(vkBindImageMemory(dev, image, device_mem, 0));
	VkBufferCreateInfo bi = {
		.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
		.size = BYTES, .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT,
	};
	CHECK(vkCreateBuffer(dev, &bi, NULL, &buffer));
	vkGetBufferMemoryRequirements(dev, buffer, &req);
	host_mem = allocate(dev, gpu, req, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
	    VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
	CHECK(vkBindBufferMemory(dev, buffer, host_mem, 0));
	CHECK(vkMapMemory(dev, host_mem, 0, BYTES, 0, &mapped));
	VkCommandPoolCreateInfo pci = {
		.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
		.queueFamilyIndex = family,
	};
	CHECK(vkCreateCommandPool(dev, &pci, NULL, &pool));
	VkCommandBufferAllocateInfo ai = {
		.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
		.commandPool = pool, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY,
		.commandBufferCount = 1,
	};
	CHECK(vkAllocateCommandBuffers(dev, &ai, &cmd));
	VkFenceCreateInfo fi = {.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
	CHECK(vkCreateFence(dev, &fi, NULL, &fence));
	VkCommandBufferBeginInfo begin = {
		.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
		.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
	};
	VkBufferImageCopy copy = {
		.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
		.imageExtent = {WIDTH, HEIGHT, 1},
	};
	VkMemoryBarrier host = {
		.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER,
		.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
		.dstAccessMask = VK_ACCESS_HOST_READ_BIT,
	};
	VkSubmitInfo submit = {
		.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
		.commandBufferCount = 1, .pCommandBuffers = &cmd,
	};
	for (unsigned frame = 0; frame <= COUNT; frame++) {
		uint8_t pixel[4] = {frame * 7, 255 - frame * 3, frame * 5, 255};
		VkClearColorValue color;
		for (unsigned i = 0; i < 4; i++)
			color.float32[i] = pixel[i] / 255.0f;
		VkImageMemoryBarrier barrier = {
			.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
			.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
			.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
			.image = image, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1},
			.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED,
			.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
			.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
		};
		CHECK(vkResetCommandPool(dev, pool, 0));
		CHECK(vkBeginCommandBuffer(cmd, &begin));
		vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
		    VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1, &barrier);
		vkCmdClearColorImage(cmd, image, barrier.newLayout, &color, 1,
		    &barrier.subresourceRange);
		barrier.oldLayout = barrier.newLayout;
		barrier.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
		barrier.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
		barrier.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
		vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT,
		    VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1, &barrier);
		vkCmdCopyImageToBuffer(cmd, image, barrier.newLayout, buffer, 1, &copy);
		vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TRANSFER_BIT,
		    VK_PIPELINE_STAGE_HOST_BIT, 0, 1, &host, 0, NULL, 0, NULL);
		CHECK(vkEndCommandBuffer(cmd));
		CHECK(vkResetFences(dev, 1, &fence));
		start = now();
		CHECK(vkQueueSubmit(queue, 1, &submit, fence));
		CHECK(vkWaitForFences(dev, 1, &fence, VK_TRUE, 5000000000ULL));
		if (frame != 0)
			times[frame - 1] = now() - start;
		for (unsigned i = 0; i < BYTES; i += 4)
			if (memcmp((uint8_t *)mapped + i, pixel, 4) != 0)
				errx(1, "bad pixel %u in frame %u", i / 4, frame);
	}
	qsort(times, COUNT, sizeof(times[0]), compare);
	printf("VULKAN_FRAMES %u %ux%u submit_to_fence_ns p50=%llu p95=%llu p99=%llu\n",
	    COUNT, WIDTH, HEIGHT, (unsigned long long)times[15],
	    (unsigned long long)times[30], (unsigned long long)times[31]);
	vkDestroyFence(dev, fence, NULL);
	vkDestroyCommandPool(dev, pool, NULL);
	vkUnmapMemory(dev, host_mem);
	vkDestroyBuffer(dev, buffer, NULL);
	vkFreeMemory(dev, host_mem, NULL);
	vkDestroyImage(dev, image, NULL);
	vkFreeMemory(dev, device_mem, NULL);
	vkDestroyDevice(dev, NULL);
}

int
main(int argc, char **argv)
{
	VkInstance instance;
	VkPhysicalDevice *devices;
	uint32_t count;

	if (argc > 2 || (argc == 2 && argv[1][0] == '\0'))
		errx(1, "usage: vulkan_frames [required-non-CPU-device-name]");
	VkInstanceCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
	CHECK(vkCreateInstance(&ci, NULL, &instance));
	CHECK(vkEnumeratePhysicalDevices(instance, &count, NULL));
	if (count == 0)
		errx(1, "no devices");
	if ((devices = calloc(count, sizeof(*devices))) == NULL)
		err(1, "calloc");
	CHECK(vkEnumeratePhysicalDevices(instance, &count, devices));
	/* Exercise the default device, as an application without overrides would. */
	exercise(devices[0], argc == 2 ? argv[1] : NULL);
	free(devices);
	vkDestroyInstance(instance, NULL);
	return (0);
}
