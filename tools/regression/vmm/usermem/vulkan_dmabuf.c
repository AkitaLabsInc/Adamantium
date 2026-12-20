/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Native host-visible Vulkan DMA-BUF coherence test. Requires Vulkan headers
 * and the Vulkan loader: cc -O2 vulkan_dmabuf.c -lvulkan -o vulkan_dmabuf
 */
#include <sys/mman.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <vulkan/vulkan.h>

#define CHECK(call) do { VkResult result = (call); if (result != VK_SUCCESS) { \
	fprintf(stderr, "%s failed: %d\n", #call, result); exit(1); } } while (0)
#define SIZE 65536

int
main(void)
{
	VkInstance instance;
	VkApplicationInfo app = { .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
	    .apiVersion = VK_API_VERSION_1_1 };
	VkInstanceCreateInfo ici = { .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
	    .pApplicationInfo = &app };
	VkPhysicalDevice *devices, physical;
	VkPhysicalDeviceMemoryProperties props;
	VkPhysicalDeviceProperties properties;
	VkQueueFamilyProperties *queues;
	VkDevice device;
	VkQueue queue;
	VkBuffer buffer;
	VkDeviceMemory memory = VK_NULL_HANDLE;
	VkMemoryRequirements requirements;
	VkCommandPool pool;
	VkCommandBuffer cmd;
	VkFence fence;
	uint32_t count, family, type;
	float priority = 1;
	void *vkmap, *fdmap = MAP_FAILED;
	int fd = -1;
	const char *extensions[] = { VK_KHR_EXTERNAL_MEMORY_FD_EXTENSION_NAME,
	    VK_EXT_EXTERNAL_MEMORY_DMA_BUF_EXTENSION_NAME };

	CHECK(vkCreateInstance(&ici, NULL, &instance));
	CHECK(vkEnumeratePhysicalDevices(instance, &count, NULL));
	assert(count != 0);
	devices = calloc(count, sizeof(*devices));
	assert(devices != NULL);
	CHECK(vkEnumeratePhysicalDevices(instance, &count, devices));
	physical = devices[0];
	for (uint32_t i = 0; i < count; i++) {
		vkGetPhysicalDeviceProperties(devices[i], &properties);
		if (properties.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) {
			physical = devices[i];
			break;
		}
	}
	free(devices);
	vkGetPhysicalDeviceProperties(physical, &properties);
	vkGetPhysicalDeviceMemoryProperties(physical, &props);
	vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, NULL);
	queues = calloc(count, sizeof(*queues));
	assert(queues != NULL);
	vkGetPhysicalDeviceQueueFamilyProperties(physical, &count, queues);
	for (family = 0; family < count; family++)
		if ((queues[family].queueFlags & (VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT |
		    VK_QUEUE_TRANSFER_BIT)) != 0)
			break;
	free(queues);
	assert(family < count);
	VkDeviceQueueCreateInfo qci = { .sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
	    .queueFamilyIndex = family, .queueCount = 1, .pQueuePriorities = &priority };
	VkDeviceCreateInfo dci = { .sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
	    .queueCreateInfoCount = 1, .pQueueCreateInfos = &qci,
	    .enabledExtensionCount = 2, .ppEnabledExtensionNames = extensions };
	CHECK(vkCreateDevice(physical, &dci, NULL, &device));
	vkGetDeviceQueue(device, family, 0, &queue);
	VkExternalMemoryBufferCreateInfo external = {
	    .sType = VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_BUFFER_CREATE_INFO,
	    .handleTypes = VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT };
	VkBufferCreateInfo bci = { .sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .pNext = &external,
	    .size = SIZE, .usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT, .sharingMode = VK_SHARING_MODE_EXCLUSIVE };
	CHECK(vkCreateBuffer(device, &bci, NULL, &buffer));
	vkGetBufferMemoryRequirements(device, buffer, &requirements);
	VkMemoryDedicatedAllocateInfo dedicated = { .sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO,
	    .buffer = buffer };
	VkExportMemoryAllocateInfo export = { .sType = VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO,
	    .pNext = &dedicated, .handleTypes = VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT };
	PFN_vkGetMemoryFdKHR get_fd = (PFN_vkGetMemoryFdKHR)vkGetDeviceProcAddr(device, "vkGetMemoryFdKHR");
	assert(get_fd != NULL);
	for (type = 0; type < props.memoryTypeCount; type++) {
		if ((requirements.memoryTypeBits & (1U << type)) == 0 ||
		    (props.memoryTypes[type].propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) == 0)
			continue;
		VkMemoryAllocateInfo alloc = { .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
		    .pNext = &export, .allocationSize = requirements.size, .memoryTypeIndex = type };
		if (vkAllocateMemory(device, &alloc, NULL, &memory) != VK_SUCCESS)
			continue;
		VkMemoryGetFdInfoKHR fdinfo = { .sType = VK_STRUCTURE_TYPE_MEMORY_GET_FD_INFO_KHR,
		    .memory = memory, .handleType = VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT };
		if (get_fd(device, &fdinfo, &fd) == VK_SUCCESS) {
			fdmap = mmap(NULL, requirements.size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
			if (fdmap != MAP_FAILED)
				break;
			close(fd);
			fd = -1;
		}
		vkFreeMemory(device, memory, NULL);
		memory = VK_NULL_HANDLE;
	}
	if (memory == VK_NULL_HANDLE || fdmap == MAP_FAILED) {
		fprintf(stderr, "%s has no mappable exported DMA-BUF memory type\n", properties.deviceName);
		return (1);
	}
	CHECK(vkBindBufferMemory(device, buffer, memory, 0));
	CHECK(vkMapMemory(device, memory, 0, requirements.size, 0, &vkmap));
	VkMappedMemoryRange mapped = { .sType = VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE,
	    .memory = memory, .size = VK_WHOLE_SIZE };
	memset(vkmap, 0x75, SIZE);
	CHECK(vkFlushMappedMemoryRanges(device, 1, &mapped));
	assert(((uint8_t *)fdmap)[SIZE - 1] == 0x75);
	memset(fdmap, 0x39, SIZE);
	CHECK(vkInvalidateMappedMemoryRanges(device, 1, &mapped));
	assert(((uint8_t *)vkmap)[SIZE - 1] == 0x39);
	VkCommandPoolCreateInfo pci = { .sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
	    .queueFamilyIndex = family };
	CHECK(vkCreateCommandPool(device, &pci, NULL, &pool));
	VkCommandBufferAllocateInfo cai = { .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
	    .commandPool = pool, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1 };
	CHECK(vkAllocateCommandBuffers(device, &cai, &cmd));
	VkCommandBufferBeginInfo begin = { .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO };
	CHECK(vkBeginCommandBuffer(cmd, &begin));
	vkCmdFillBuffer(cmd, buffer, 0, SIZE, 0x12345678);
	CHECK(vkEndCommandBuffer(cmd));
	VkFenceCreateInfo fci = { .sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO };
	CHECK(vkCreateFence(device, &fci, NULL, &fence));
	VkSubmitInfo submit = { .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount = 1,
	    .pCommandBuffers = &cmd };
	CHECK(vkQueueSubmit(queue, 1, &submit, fence));
	CHECK(vkWaitForFences(device, 1, &fence, VK_TRUE, UINT64_C(5000000000)));
	CHECK(vkInvalidateMappedMemoryRanges(device, 1, &mapped));
	for (size_t i = 0; i < SIZE / sizeof(uint32_t); i++)
		assert(((uint32_t *)fdmap)[i] == 0x12345678);
	printf("%s: host-visible DMA-BUF memory type %u, CPU and GPU coherence passed\n",
	    properties.deviceName, type);
	vkDestroyFence(device, fence, NULL);
	vkDestroyCommandPool(device, pool, NULL);
	vkUnmapMemory(device, memory);
	munmap(fdmap, requirements.size);
	close(fd);
	vkDestroyBuffer(device, buffer, NULL);
	vkFreeMemory(device, memory, NULL);
	vkDestroyDevice(device, NULL);
	vkDestroyInstance(instance, NULL);
	return (0);
}
