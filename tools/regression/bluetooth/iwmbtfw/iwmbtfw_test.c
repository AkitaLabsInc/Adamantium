/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/endian.h>

#undef NDEBUG
#include <assert.h>
#include <libusb.h>
#include <stddef.h>
#include <string.h>

#include "iwmbt_dbg.h"
#include "iwmbt_fw.h"
#include "iwmbt_hw.h"

int iwmbt_do_debug, iwmbt_do_info;

static const uint8_t *expected;
static size_t remaining;
static uint16_t opcode;
static uint8_t event_length;

/* Emulate only the two USB transfers used for HCI commands. */
int
libusb_control_transfer(libusb_device_handle *hdl __unused,
    uint8_t type __unused, uint8_t request __unused, uint16_t value __unused,
    uint16_t index __unused, uint8_t *data, uint16_t len,
    uint32_t timeout __unused)
{
	const struct iwmbt_hci_cmd *cmd = (const void *)data;

	assert(len == IWMBT_HCI_CMD_SIZE(cmd));
	opcode = cmd->opcode;
	if (opcode == htole16(0xfc8b)) {
		assert(remaining > 0 && cmd->length == *expected + 1);
		assert(cmd->length <= remaining);
		assert(memcmp(cmd->data, expected, cmd->length) == 0);
		expected += cmd->length;
		remaining -= cmd->length;
	} else {
		assert(opcode == htole16(0xfc05));
	}
	return (len);
}

int
libusb_interrupt_transfer(libusb_device_handle *hdl __unused,
    uint8_t endpoint, uint8_t *data, int len, int *transferred,
    uint32_t timeout __unused)
{
	struct iwmbt_hci_event_cmd_compl *event = (void *)data;

	assert(endpoint == IWMBT_INTERRUPT_ENDPOINT_ADDR);
	*transferred = IWMBT_HCI_EVT_COMPL_SIZE(uint16_t);
	assert(len >= *transferred);
	memset(data, 0, *transferred);
	event->header.event = NG_HCI_EVENT_COMMAND_COMPL;
	event->header.length = event_length;
	event->opcode = opcode;
	return (0);
}

int
main(void)
{
	char name[] = "test.ddc";
	uint8_t records[] = { 3, 1, 2, 0xaa, 2, 3, 0xbb };
	struct iwmbt_firmware fw = {
		.fwname = name, .buf = records, .len = sizeof(records)
	};
	struct iwmbt_version_tlv version = { 0 };
	uint8_t tlvs[] = { 0, IWMBT_TLV_BUILD_NUM, 1, 0x12,
	    IWMBT_TLV_IMAGE_TYPE, 1, TLV_IMG_TYPE_OPERATIONAL };
	uint8_t data[255], len;

	/* A short field must not consume bytes of the following field. */
	assert(iwmbt_parse_tlv(tlvs, sizeof(tlvs), &version) == 0);
	assert(version.build_num == 0);
	assert(version.img_type == TLV_IMG_TYPE_OPERATIONAL);

	event_length = IWMBT_HCI_EVENT_COMPL_HEAD_SIZE;
	assert(iwmbt_read_version_tlv(NULL, data, &len) == -1);
	event_length = IWMBT_HCI_EVENT_COMPL_HEAD_SIZE + 3;
	assert(iwmbt_read_version_tlv(NULL, data, &len) == -1);
	event_length = IWMBT_HCI_EVENT_COMPL_HEAD_SIZE + 2;
	assert(iwmbt_read_version_tlv(NULL, data, &len) == 0 && len == 2);

	/* Send every byte of each DDC record, including its last byte. */
	expected = records;
	remaining = sizeof(records);
	assert(iwmbt_load_ddc(NULL, &fw) == 0);
	assert(remaining == 0);
	fw.len = records[0];
	assert(iwmbt_load_ddc(NULL, &fw) == -1);
	return (0);
}
